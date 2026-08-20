"""Pydantic models for request/response"""
from pydantic import BaseModel, Field, EmailStr
from typing import List, Dict, Any, Optional, Literal
from datetime import datetime


class UserContext(BaseModel):
    user_email: EmailStr
    org_id: Optional[int] = None
    org_name: Optional[str] = None
    is_admin: bool = False
    role: Optional[str] = None
    department: Optional[str] = None
    region: Optional[str] = None


class QueryRequest(BaseModel):
    query: str = Field(..., min_length=1, description="Natural language query")
    user_email: EmailStr = Field(..., description="User email for RLS filtering")
    max_rows: int = Field(default=100, ge=1, le=10000, description="Maximum rows to return")
    generate_graph: bool = Field(default=True, description="Whether to generate graph code")
    thread_id: Optional[str] = Field(
        default=None,
        description="Conversation thread id; omit to start a new thread",
    )


class TableIdentificationResponse(BaseModel):
    relevant_tables: List[str]
    execution_time: float


class SQLValidationIssue(BaseModel):
    severity: str  # "error" or "warning"
    category: str
    message: str
    detail: Optional[str] = None


class SQLValidationResult(BaseModel):
    valid: bool = True
    issues: List[SQLValidationIssue] = Field(default_factory=list)
    tables_found: List[str] = Field(default_factory=list)
    columns_found: List[Dict[str, Any]] = Field(default_factory=list)
    joins_found: List[Dict[str, Any]] = Field(default_factory=list)


class SQLGenerationResponse(BaseModel):
    sql_query: str
    sql_explanation: str
    execution_time: float
    validation: Optional[SQLValidationResult] = None


class QueryResultResponse(BaseModel):
    columns: List[str]
    rows: List[Dict[str, Any]]
    row_count: int
    execution_time: float


class GraphInsight(BaseModel):
    type: Literal["trend", "anomaly", "peak", "comparison", "outlier", "distribution", "seasonality"]
    severity: Literal["info", "warning", "success", "error"] = "info"
    message: str
    icon: Optional[str] = None
    value: Optional[float] = None


class GraphConfig(BaseModel):
    x_axis: Optional[str] = None
    y_axis: Optional[str] = None
    color_by: Optional[str] = None
    aggregation: Optional[str] = None
    color_scheme: Optional[str] = "business"
    orientation: Optional[str] = "v"


class GraphGenerationResponse(BaseModel):
    graph_type: Literal["line", "bar", "pie", "scatter", "area", "histogram", "box", "heatmap"]
    plotly_json: Dict[str, Any]
    config: GraphConfig
    suggested_insights: List[GraphInsight] = Field(default_factory=list)
    row_count: int = 0
    generation_time: float = 0.0


class RetrievalPipelineResponse(BaseModel):
    tables: List[Dict[str, Any]] = Field(default_factory=list)
    table_names: List[str] = Field(default_factory=list)
    relationships: List[Dict[str, Any]] = Field(default_factory=list)
    relationships_approved: List[Dict[str, Any]] = Field(default_factory=list)
    relationships_suggested: List[Dict[str, Any]] = Field(default_factory=list)
    columns: List[Dict[str, Any]] = Field(default_factory=list)
    measures: List[Dict[str, Any]] = Field(default_factory=list)
    total_time: float = 0.0


class FullAnalysisResponse(BaseModel):
    query: str
    user_context: Optional[UserContext] = None
    retrieval: Optional[RetrievalPipelineResponse] = None
    tables: TableIdentificationResponse
    sql: SQLGenerationResponse
    results: QueryResultResponse
    nlp_response: str
    graph: Optional[GraphGenerationResponse]
    total_execution_time: float
    timestamp: datetime
    rls_applied: bool = False
    sql_validation: Optional[SQLValidationResult] = None
    measures: List[Dict[str, Any]] = Field(default_factory=list)
    thread_id: Optional[str] = Field(
        default=None,
        description="Conversation thread id for follow-up asks",
    )


class HealthCheckResponse(BaseModel):
    status: str
    timestamp: datetime
    database_connected: bool
    llm_clients_initialized: bool = True
    metadata_tables_loaded: bool = False
    metadata_relationships_loaded: bool = False
    retrieval_pipeline_ready: bool = False


class FacetCount(BaseModel):
    value: str
    count: int

class FacetedSearchResponse(BaseModel):
    results: List[Dict[str, Any]] = Field(default_factory=list)
    facets: Dict[str, List[FacetCount]] = Field(default_factory=dict)
    total_time: float = 0.0


class ErrorResponse(BaseModel):
    error: str
    detail: Optional[str] = None


class DownloadRequest(BaseModel):
    query: Optional[str] = Field(None, description="Natural language query")
    sql_query: Optional[str] = Field(None, description="Direct SQL query")
    user_email: EmailStr = Field(..., description="User email for RLS filtering")
    max_rows: int = Field(default=10000, ge=1, le=100000, description="Maximum rows to download")
    query_type: Literal["nlp", "sql"] = Field(default="nlp", description="Type of query: 'nlp' or 'sql'")


class UserOrganizationRequest(BaseModel):
    user_email: EmailStr = Field(..., description="User email to lookup")


class OrganizationInfo(BaseModel):
    org_id: int
    org_name: str


class UserOrganizationResponse(BaseModel):
    user_email: EmailStr
    user_name: str
    organizations: List[OrganizationInfo]


class SQLExecuteRequest(BaseModel):
    sql_query: str = Field(..., min_length=1, description="SQL query to execute")
    user_email: EmailStr = Field(..., description="User email for RLS filtering")
    max_rows: int = Field(default=100, ge=1, le=10000, description="Maximum rows to return")
