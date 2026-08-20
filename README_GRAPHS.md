# Graph generation

How Experian Analytics Copilot turns SQL result sets into Plotly charts for the API and Streamlit UI.

Related code:
- `app/services/graph_service.py` — chart build + heuristics
- `app/services/llm_service.py` — `suggest_graph_type_and_config`
- `app/api/v1/endpoints/analysis.py` — optional graph step on `/analysis`
- `app/models.py` — `GraphGenerationResponse`, `GraphConfig`, `GraphInsight`
- `frontend/app.py` — renders `plotly_json` with `st.plotly_chart`

General setup: [README.md](README.md). RLS runs before results/graphs (see RLS section in README).

---

## When a graph is generated

On `POST /api/v1/analysis/`:

| Condition | Result |
|-----------|--------|
| `generate_graph: false` | `graph` is null / skipped |
| `generate_graph: true` (default) and result rows exist | Graph pipeline runs after SQL execute |
| Empty result set | No graph |
| Single row with only one numeric metric | No graph (not enough series) |
| Graph step errors | Analysis still returns; `graph` may be null |

Streamlit: sidebar checkbox **Generate chart** maps to `generate_graph`.

---

## Pipeline (tiers)

```
SQL result DataFrame
        │
        ▼
Tier 0 — empty? → no graph
        │
        ▼
Tier 1 — exactly 1 row + 2 numeric columns
         → donut/pie of those two metrics (no LLM call)
        │
        ▼
Tier 2 — LLM (deployment B) suggests chart_type, x_axis, y_axis, title
        │
        ▼
Tier 3 — heuristics override bad LLM choices
        │
        ▼
Build Plotly JSON + config + suggested_insights
```

Large frames are capped at **1000 rows** before charting. Bar charts show top **20** categories; pie keeps top slices and rolls the rest into **Others**.

---

## Supported chart types

| Type | Typical use |
|------|-------------|
| `bar` | Categories vs counts/amounts (default fallback) |
| `pie` | Few categories or binary splits |
| `line` | Trends over a date-like x-axis |
| `area` | Same as line-style filled trends |
| `scatter` | Two numeric axes |
| `histogram` | Distribution of one numeric column |
| `box` | Spread / quartiles |

`heatmap` appears on the response model but is not built by the current generators (unknown types fall back to `bar`).

### Heuristics (Tier 3 examples)

- Pie with more than 10 unique x values → `bar`
- `bar` on a date-like x column → `line`
- `bar` with exactly 2 non-date categories → `pie`
- `scatter` with non-numeric axis → `bar`
- `line` on non-date categorical x with many values → `bar`

---

## Request / response

### Request (analysis)

```json
{
  "query": "For each work state, how many open E-verify cases are there?",
  "user_email": "analyst@company.com",
  "max_rows": 100,
  "generate_graph": true
}
```

### Response `graph` object

```json
{
  "graph_type": "bar",
  "plotly_json": {
    "data": [{ "type": "bar", "x": ["TX", "CA"], "y": [75, 40], "...": "..." }],
    "layout": { "title": { "text": "..." }, "xaxis": {}, "yaxis": {} }
  },
  "config": {
    "x_axis": "I9_WorkState",
    "y_axis": "OpenCases",
    "aggregation": "sum",
    "orientation": "v",
    "color_scheme": "business"
  },
  "suggested_insights": [
    {
      "type": "comparison",
      "severity": "info",
      "message": "..."
    }
  ],
  "row_count": 12,
  "generation_time": 1.2
}
```

Frontend should prefer **`plotly_json`** (Plotly figure dict). Streamlit:

```python
from plotly.io import from_json
fig = from_json(json.dumps(graph["plotly_json"]))
st.plotly_chart(fig, use_container_width=True)
```

---

## LLM role

`llm_service.suggest_graph_type_and_config` (Azure OpenAI **client B**) receives:

- User question
- Small sample of the result frame
- Column names / dtypes

It returns JSON with `chart_type`, `x_axis`, `y_axis`, `title`, `reasoning`. Invalid or missing fields fall back to **bar** and first columns where needed.

Graph generation does **not** re-run SQL and does **not** change RLS. It only visualizes the already-filtered result set.

---

## Config / deps

- Uses the same Azure OpenAI **B** deployment as SQL generation (`ENDPOINT_URL_B`, `DEPLOYMENT_NAME_B`, `AZURE_OPENAI_API_KEY_B`).
- Python: `pandas`, Plotly-compatible JSON (frontend needs `plotly` to render).
- No extra graph-specific env vars today.

---

## Troubleshooting

| Symptom | Likely cause |
|---------|----------------|
| `graph` is null | `generate_graph=false`, empty results, or single-metric single row |
| Wrong chart type | LLM pick; check Tier 3 heuristics or tighten prompts |
| Axes look wrong | Column names from SQL aliases; rename in SQL or re-ask |
| Streamlit blank chart | Missing `plotly` in frontend env, or `plotly_json` absent |
| Slow analysis | Graph LLM call runs after SQL; disable chart for speed tests |

---

## Files to change if you extend graphs

| Change | Where |
|--------|--------|
| New chart type renderer | `graph_service.py` generators map |
| Better type selection | `llm_service.suggest_graph_type_and_config` + `_apply_chart_heuristics` |
| Response shape | `models.py` → `GraphGenerationResponse` |
| UI toggle / render | `frontend/app.py` |
