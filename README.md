# EXPERIAN Agent API

FastAPI-based intelligent data query system that converts natural language questions into SQL queries, executes them, and provides insights with AI-powered analysis and visualizations.

![Python](https://img.shields.io/badge/python-3.8+-blue.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-0.109.0-green.svg)
![License](https://img.shields.io/badge/license-MIT-blue.svg)

**Related docs**
- [Graph generation](README_GRAPHS.md)

---

## Table of Contents

- [Features](#features)
- [Architecture](#architecture)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Row-Level Security (RLS)](#row-level-security-rls)
- [Graph generation](#graph-generation)
- [Project Structure](#project-structure)
- [API Endpoints](#api-endpoints)
- [Usage Examples](#usage-examples)
- [Testing](#testing)
- [Deployment](#deployment)
- [Troubleshooting](#troubleshooting)
- [Contributing](#contributing)
- [License](#license)

---

## Features

### Core Capabilities
- **Natural Language to SQL**: Convert plain English questions to SQL queries
- **Dual Query Modes**: Support both NLP and direct SQL queries
- **Intelligent Table Identification**: Azure AI Search / metadata-driven table retrieval
- **SQL Explanation**: Provides human-readable explanations of generated queries
- **Data Export**: Download results as CSV files
- **Graph Generation**: AI-selected Plotly charts (see [README_GRAPHS.md](README_GRAPHS.md))
- **Multi-LLM Support**: Uses two Azure OpenAI models for different tasks

### Security & Performance
- **Row-Level Security (RLS)**: Filters rows by the caller's organization (`OrgId`) via Fabric `UserSecurity`
- **SQL Injection Protection**: Validates and sanitizes SQL queries
- **Query Validation**: Pre-execution query validation
- **Row Limiting**: Configurable maximum row limits
- **Error Handling**: Comprehensive error messages
- **Logging**: Detailed execution logging

### 🔗 Integration Ready
- **RESTful API**: Standard HTTP/JSON interface
- **CORS Enabled**: Ready for frontend integration
- **OpenAPI/Swagger**: Auto-generated API documentation
- **React Compatible**: Optimized for modern web frameworks

---

## Architecture

**Current runtime path:** table discovery and SQL schema context come from **Azure AI Search** (nested per-table documents with `columns[]` / `relationships[]`). There is no local schema catalog on the live Ask path, and no hardcoded table pins — related tables are expanded from Search metadata when the question needs dimensions not on the shortlisted fact tables.

### Request Flow

1. **User submits query** (natural language or SQL) with `user_email`
2. **Retrieval** (Azure AI Search hybrid search → tables + nested schema / content; optional related-table expansion)
3. **SQL Generation** (LLM generates SQL from Search context)
4. **SQL validation / repair** (identifiers checked against Search schema; soft repairs before execute)
5. **RLS** (inject `OrgId` filter for non-admin users when the main table is involved)
6. **Execution** (query runs on Fabric)
7. **Analysis** (LLM generates NLP summary)
8. **Optional graph** (Plotly JSON when `generate_graph=true`)
9. **Response** (JSON data or CSV file)

---

## 📋 Prerequisites

- **Python**: 3.8 or higher
- **Fabric SQL**: warehouse / lakehouse SQL endpoint + ODBC Driver 18
- **Azure OpenAI**: chat + embedding deployments
- **Azure AI Search**: populated metadata index (`AI_SEARCH_*`)
- **ODBC Driver**: ODBC Driver 18 for SQL Server

### System Requirements
- **Memory**: 4GB minimum, 8GB recommended
- **Storage**: 1GB for application and dependencies
- **Network**: Internet connection for Azure OpenAI API

---

## 🚀 Installation

### 1. Clone the Repository

```bash
git clone https://github.com/SaadhanaGN/ES_Analytics.git
cd ES_Analytics
```

Repo: [https://github.com/SaadhanaGN/ES_Analytics](https://github.com/SaadhanaGN/ES_Analytics)

### 2. Create Virtual Environment

```bash
# Windows
python -m venv venv
venv\Scripts\activate

# macOS/Linux
python3 -m venv venv
source venv/bin/activate
```

### 3. Install Dependencies

```bash
pip install -r requirements.txt
```

### 4. Install ODBC Driver (if not installed)

**Windows:**
- Download from [Microsoft ODBC Downloads](https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server)

**Linux:**
```bash
curl https://packages.microsoft.com/keys/microsoft.asc | sudo apt-key add -
curl https://packages.microsoft.com/config/ubuntu/$(lsb_release -rs)/prod.list | sudo tee /etc/apt/sources.list.d/mssql-release.list
sudo apt-get update
sudo ACCEPT_EULA=Y apt-get install -y msodbcsql18
```

**macOS:**
```bash
brew tap microsoft/mssql-release https://github.com/Microsoft/homebrew-mssql-release
brew update
HOMEBREW_ACCEPT_EULA=Y brew install msodbcsql18
```

---

## Row-Level Security (RLS)

RLS ensures each caller only sees rows for their organization(s). Implementation: `app/services/rls_service.py`.

### How it works

```
Request (user_email)
        │
        ▼
Lookup UserSecurity (Fabric)  →  OrgId(s) for that email
        │
        ▼
If RLS enabled and user is not admin
  and SQL references MAIN_TABLE_WITH_ORGID
        │
        ▼
Inject WHERE  alias.OrgId = <id>   or   alias.OrgId IN (...)
        │
        ▼
Execute filtered SQL  →  response includes rls_applied: true|false
```

### Active behavior (current code)

| Rule | Behavior |
|------|----------|
| `RLS_ENABLED=false` | No filter; `rls_applied=false` |
| Email in `ADMIN_USERS` | Bypass filter (full data) |
| SQL does **not** mention `MAIN_TABLE_WITH_ORGID` | No filter applied |
| SQL mentions main table + user has OrgIds | Inject `OrgId` / `IN (...)` |
| User has no OrgIds and DB is up | Request fails (no org access) |
| DB unavailable | Lookup falls back / may bypass (see service logs) |

Active path is **Fabric `UserSecurity` + `OrgId`**. Catalog / multi-dimensional policy code exists but is commented out in `rls_service.py`.

### Config

RLS is controlled via environment settings managed by the team (`RLS_ENABLED`, `ADMIN_USERS`, `USER_SECURITY_TABLE`, `MAIN_TABLE_WITH_ORGID`, etc.). Do not commit secrets.

Expected `UserSecurity` shape (minimum): `UserEmail`, `OrgId`, `OrgName` (and optionally display name).

### Where it runs in the API

- `POST /api/v1/analysis/` — apply RLS before execute; response fields `user_context`, `rls_applied`
- `POST /api/v1/analysis/download-csv` — same filter before CSV export
- `POST /api/v1/user/organization` — returns orgs for an email (no SQL rewrite)

Every analysis request must send `user_email`. Streamlit collects it from the sidebar (required before Ask).

### Example

```json
{
  "query": "Show plan counts by type",
  "user_email": "analyst@company.com",
  "max_rows": 100,
  "generate_graph": true
}
```

Generated SQL (conceptually) gains a predicate like `c.OrgId = 123` when `MAIN_TABLE_WITH_ORGID` appears in the query. Admins listed in `ADMIN_USERS` skip that predicate.

---

## Graph generation

Charts are optional on analysis (`generate_graph`, default `true`). The API returns Plotly JSON the frontend (Streamlit / React) can render.

Summary:

1. After SQL results are available, `GraphService` may call the LLM to pick chart type + axes.
2. Heuristics correct common bad picks (e.g. pie with too many slices → bar).
3. Response includes `graph.graph_type`, `graph.plotly_json`, `graph.config`, `graph.suggested_insights`.


---

## Project Structure

```
experian-api/
├── app/
│   ├── __init__.py
│   ├── main.py                    # FastAPI application entry point
│   ├── config.py                  # Configuration settings
│   ├── models.py                  # Pydantic models
│   ├── dependencies.py            # Dependency injection
│   │
│   ├── api/
│   │   └── v1/
│   │       ├── router.py          # Main API router
│   │       └── endpoints/
│   │           ├── analysis.py    # Full analysis & CSV export
│   │           ├── tables.py      # Table identification
│   │           ├── sql.py         # SQL generation & execution
│   │           └── health.py      # Health check
│   │
│   ├── services/
│   │   ├── llm_service.py              # Azure OpenAI
│   │   ├── database_service.py         # Fabric SQL
│   │   ├── retrieval_pipeline.py       # AI Search → SQL context
│   │   ├── vector_search_service.py    # Search client / hybrid query
│   │   ├── sql_validation_service.py   # SQL vs Search schema
│   │   ├── search_index_manager.py     # Index schema + document upload
│   │   ├── search_indexer_manager.py   # Admin reindex orchestration
│   │   ├── graph_service.py            # Plotly charts
│   │   ├── rls_service.py              # OrgId RLS
│   │   └── popularity_tracker.py       # Search popularity signals
│   │
│   ├── core/                      # prompts, exceptions
│   └── utils/                     # helpers, query intent
│
├── frontend/                      # Streamlit UI
├── prompts.json
└── README.md
```

---

## 🔌 API Endpoints

### Health Check

#### `GET /health`
Check API health status.

**Response:**
```json
{
  "status": "healthy",
  "timestamp": "2024-01-15T10:30:00",
  "database_connected": true,
  "llm_clients_initialized": true
}
```

---

### Full Analysis

#### `POST /api/v1/analysis/`
Complete end-to-end analysis with NLP response and graph code.

**Request:**
```json
{
  "query": "What is the distribution of plan types across the data?",
  "user_email": "analyst@company.com",
  "max_rows": 100,
  "generate_graph": true
}
```

**Response:**
```json
{
  "query": "What is the distribution of plan types?",
  "tables": {
    "relevant_tables": ["Plans"],
    "execution_time": 2.1
  },
  "sql": {
    "sql_query": "SELECT PlanType, COUNT(*) AS Count...",
    "sql_explanation": "This query counts records by plan type...",
    "execution_time": 1.5
  },
  "results": {
    "columns": ["PlanType", "Count"],
    "rows": [{"PlanType": "Premium", "Count": 450}],
    "row_count": 3,
    "execution_time": 0.3
  },
  "nlp_response": "The data shows three plan types...",
  "graph": {
    "graph_code": "import plotly.express as px...",
    "success": true,
    "execution_time": 1.0
  },
  "total_execution_time": 5.9,
  "timestamp": "2024-01-15T14:30:00"
}
```

---

### CSV Export

#### `POST /api/v1/analysis/download-csv`
Download query results as CSV file. Supports both NLP and SQL modes.

**Request (NLP Mode):**
```json
{
  "query": "Show me all customers",
  "query_type": "nlp",
  "max_rows": 10000
}
```

**Request (SQL Mode):**
```json
{
  "sql_query": "SELECT * FROM Customers WHERE City = 'New York'",
  "query_type": "sql",
  "max_rows": 10000
}
```

**Response:**
- File download (CSV format)
- Headers:
  - `Content-Type: text/csv`
  - `Content-Disposition: attachment; filename=results.csv`
  - `X-Row-Count: 1234`
  - `X-Query-Type: nlp`

---

### Table Identification

#### `POST /api/v1/tables/identify`
Identify relevant tables for a query.

**Request:**
```json
{
  "query": "Show me customer orders"
}
```

**Response:**
```json
{
  "relevant_tables": ["Customers", "Orders"],
  "execution_time": 2.1
}
```

---

### SQL Generation

#### `POST /api/v1/sql/generate`
Generate SQL from natural language.

**Request:**
```json
{
  "query": "What are the top 5 customers by revenue?"
}
```

**Response:**
```json
{
  "sql_query": "SELECT TOP 5 CustomerName, SUM(Amount)...",
  "sql_explanation": "This query retrieves top 5 customers...",
  "execution_time": 1.8
}
```

---

### SQL Execution

#### `POST /api/v1/sql/execute`
Execute raw SQL query.

**Request:**
```json
{
  "sql_query": "SELECT * FROM Products WHERE Price > 100"
}
```

**Response:**
```json
{
  "columns": ["ProductID", "ProductName", "Price"],
  "rows": [
    {"ProductID": 1, "ProductName": "Laptop", "Price": 999.99}
  ],
  "row_count": 10,
  "execution_time": 0.5
}
```

---

## 📖 Usage Examples

### Python

```python
import requests

# Full Analysis
response = requests.post(
    "http://localhost:8000/api/v1/analysis/",
    json={
        "query": "Show me top 10 products by sales",
        "max_rows": 100,
        "generate_graph": True
    }
)
result = response.json()
print(result['nlp_response'])

# Download CSV
response = requests.post(
    "http://localhost:8000/api/v1/analysis/download-csv",
    json={
        "query": "What is the distribution of plan types?",
        "query_type": "nlp",
        "max_rows": 5000
    }
)
with open("results.csv", "wb") as f:
    f.write(response.content)
```

### JavaScript/React

```javascript
// Full Analysis
const analyzeQuery = async (query) => {
  const response = await fetch('http://localhost:8000/api/v1/analysis/', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      query: query,
      max_rows: 100,
      generate_graph: true
    })
  });
  const data = await response.json();
  console.log(data);
};

// Download CSV
const downloadCSV = async (query) => {
  const response = await fetch('http://localhost:8000/api/v1/analysis/download-csv', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      query: query,
      query_type: 'nlp',
      max_rows: 5000
    })
  });
  
  const blob = await response.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'results.csv';
  a.click();
};
```

### cURL

```bash
# Full Analysis
curl -X POST "http://localhost:8000/api/v1/analysis/" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "Show me sales trends",
    "max_rows": 100,
    "generate_graph": true
  }'

# Download CSV
curl -X POST "http://localhost:8000/api/v1/analysis/download-csv" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "Show me all customers",
    "query_type": "nlp",
    "max_rows": 5000
  }' \
  --output results.csv
```

---

## 🧪 Testing

### Manual checks

```bash
# Test configuration loading
python -c "from app.config import settings; print('Config OK')"

# Start API and use Swagger
uvicorn app.main:app --reload
# Open http://localhost:8000/docs
```

---

## Deployment

### Using Gunicorn

```bash
gunicorn app.main:app \
  -w 4 \
  -k uvicorn.workers.UvicornWorker \
  --bind 0.0.0.0:8000 \
  --access-logfile - \
  --error-logfile -
```

### Systemd Service

Create `/etc/systemd/system/experian-api.service`:

```ini
[Unit]
Description=Experian Agent API
After=network.target

[Service]
Type=notify
User=www-data
Group=www-data
WorkingDirectory=/opt/experian-api
Environment="PATH=/opt/experian-api/venv/bin"
ExecStart=/opt/experian-api/venv/bin/gunicorn app.main:app \
  -w 4 \
  -k uvicorn.workers.UvicornWorker \
  --bind 0.0.0.0:8000

[Install]
WantedBy=multi-user.target
```

Enable and start:
```bash
sudo systemctl enable experian-api
sudo systemctl start experian-api
sudo systemctl status experian-api
```

---

## Troubleshooting

### Common Issues

#### 1. Import Error: `Literal` not found

**Error:**
```
NameError: name 'Literal' is not defined
```

**Solution:**
```python
# In app/models.py, ensure this import:
from typing import List, Dict, Any, Optional, Literal
```

#### 2. Database Connection Failed

**Error:**
```
pyodbc.Error: Connection failed
```

**Solution:**
- Verify credentials in `.env`
- Check firewall rules
- Ensure ODBC driver is installed
- Test connection string:
  ```python
  python -c "import pyodbc; conn = pyodbc.connect('YOUR_CONNECTION_STRING'); print('✅ Connected')"
  ```

#### 3. Prompts File Not Found

**Error:**
```
FileNotFoundError: Prompts file not found: prompts.json
```

**Solution:**
- Ensure `prompts.json` exists in project root
- Check `PROMPTS_FILE` setting in `app/config.py`
- Verify file path and permissions

#### 4. Azure OpenAI API Error

**Error:**
```
openai.error.AuthenticationError
```

**Solution:**
- Verify API keys in `.env`
- Check deployment names match
- Ensure API quota is not exceeded
- Test API access:
  ```python
  from openai import AzureOpenAI
  client = AzureOpenAI(azure_endpoint="...", api_key="...")
  # Test connection
  ```

#### 5. Port Already in Use

**Error:**
```
[Errno 48] Address already in use
```

**Solution:**
```bash
# Find process using port 8000
lsof -i :8000  # macOS/Linux
netstat -ano | findstr :8000  # Windows

# Kill process or use different port
uvicorn app.main:app --reload --port 8001
```

### Enable Debug Logging

```python
# In app/main.py, change logging level:
logging.basicConfig(
    level=logging.DEBUG,  # Changed from INFO
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
```

---

## 📊 Performance Optimization

### Database Optimization
- Add indexes on frequently queried columns
- Use connection pooling
- Implement query caching

### API Optimization
- Use async database connections
- Implement rate limiting
- Add Redis caching for repeated queries

### LLM Optimization
- Cache LLM responses
- Use streaming for long responses
- Implement retry logic with exponential backoff

---

