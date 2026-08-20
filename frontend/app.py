"""Experian Analytics Copilot — Streamlit frontend

Single text input → POST /api/v1/analysis/ → displays everything.
Includes: intent-friendly replies, no stale previous answers, cleaner SQL validation UX.
"""
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components
import requests
import json
import io
import uuid

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
API_BASE = "http://localhost:8000/api/v1"

st.set_page_config(
    page_title="Experian Analytics Copilot",
    page_icon="📊",
    layout="wide",
)

# Browser-side /analysis/ fetch (visible in DevTools Network). One POST from
# the es_fetch component; result returns via setComponentValue.
_ES_FETCH = components.declare_component(
    "es_fetch",
    path=str(Path(__file__).parent / "components" / "es_fetch"),
)

# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------
if "results" not in st.session_state:
    st.session_state.results = None
if "last_submitted_query" not in st.session_state:
    st.session_state.last_submitted_query = None
if "query_input" not in st.session_state:
    st.session_state.query_input = ""
if "_fetch_state" not in st.session_state:
    st.session_state._fetch_state = None
if "_fetch_error" not in st.session_state:
    st.session_state._fetch_error = None
# Cosmos conversation memory (Feature 1/2) keys off user_email + thread_id.
# Keep one thread for the Streamlit session so follow-ups see prior questions.
if "thread_id" not in st.session_state:
    st.session_state.thread_id = str(uuid.uuid4())


def _clear_results():
    st.session_state.results = None
    st.session_state.last_submitted_query = None
    st.session_state._fetch_state = None
    st.session_state._fetch_error = None


def _new_conversation():
    """Start a fresh Cosmos thread (history will not include prior questions)."""
    _clear_results()
    st.session_state.thread_id = str(uuid.uuid4())


def _remember_thread_from_response(body: dict | None) -> None:
    """Persist thread_id returned by /analysis/ so the next Ask stays in-thread."""
    if not isinstance(body, dict):
        return
    tid = (body.get("thread_id") or "").strip()
    if tid:
        st.session_state.thread_id = tid


@st.cache_data(ttl=60, show_spinner=False)
def _cached_health(api_url: str) -> dict:
    """Avoid re-hitting Fabric/Search health on every Streamlit rerun.

    Fabric + Azure Search health often takes 4–6s, so timeout must be higher
    than that or the sidebar falsely shows 'API unreachable'.
    """
    r = requests.get(f"{api_url}/health", timeout=30)
    r.raise_for_status()
    return r.json()


# ---------------------------------------------------------------------------
# Sidebar — settings
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown("### ⚙️ Settings")
    api_url = st.text_input("API Base URL", value=API_BASE)
    user_email = st.text_input(
        "User Email",
        value="",
        placeholder="you@company.com",
        help="Required. Used for Fabric RLS (OrgId) and Cosmos conversation memory — "
             "not for Azure AI Search credentials.",
    )
    max_rows = st.slider("Max result rows", 10, 500, 100)
    generate_graph = st.checkbox("Generate chart", value=True)
    
    browser_fetch = st.checkbox(
        "Browser Network fetch",
        value=False,
        help="OFF = Streamlit server calls /analysis/ (use for ngrok / remote testers). "
             "ON = browser calls /analysis/ (local DevTools only).",
    )
    if browser_fetch:
        st.caption("Local mode: analysis/ shows in your browser Network tab.")
    else:
        st.caption("Remote/ngrok mode: Ask runs via Streamlit server → API.")
    if st.button("New conversation", use_container_width=True):
        _new_conversation()
        st.rerun()
    st.caption(f"Thread: `{st.session_state.thread_id[:8]}…` (Cosmos history)")
    st.markdown("---")
    st.markdown("**API Health**")
    try:
        health = _cached_health(api_url)
        if health.get("database_connected"):
            st.success("✅ Fabric connected")
        else:
            st.warning("⚠️ Fabric unavailable (local mode)")
        if health.get("metadata_tables_loaded"):
            st.info(f"📚 {health.get('metadata_tables_loaded', '?')} tables in catalog")
        st.caption("Health cached 60s")
    except Exception:
        st.error("❌ API unreachable")
        st.caption("Health timed out or API down")

# ---------------------------------------------------------------------------
# Main — query input
# ---------------------------------------------------------------------------
st.title("📊 Experian Analytics Copilot")
st.markdown("Ask a question about your data in plain English.")

query = st.text_input(
    "Your question",
    key="query_input",
    placeholder="e.g. how many hires by state last month?",
    label_visibility="collapsed",
)

col1, col2, col3 = st.columns([6, 1, 1])
with col2:
    ask = st.button("🔍 Ask", type="primary", use_container_width=True)
with col3:
    cancel = st.button("✕ Cancel", use_container_width=True)

# Handle Cancel — clear results only (keep thread_id for follow-ups)
if cancel:
    _clear_results()
    st.rerun()

# ---------------------------------------------------------------------------
# Query execution
# ---------------------------------------------------------------------------
if ask:
    email = (user_email or "").strip()
    question = (query or "").strip()
    if not question:
        st.warning("Please enter a question.")
    elif not email:
        # Required for Fabric RLS (OrgId) and Cosmos conversation memory (user_id).
        # Not used for Azure AI Search credentials — those come from env/config.
        st.warning("Please enter your User Email in the sidebar before Ask.")
    else:
        _clear_results()
        st.session_state.last_submitted_query = question
        payload = {
            "query": question,
            "user_email": email,
            "max_rows": max_rows,
            "generate_graph": generate_graph,
            "thread_id": st.session_state.thread_id,
        }

        if browser_fetch:
            st.session_state._fetch_state = {
                "request_id": str(uuid.uuid4()),
                "payload": payload,
            }
        else:
            # Server-side Ask: required for ngrok/remote (browser cannot reach localhost:8000).
            with st.spinner("Analyzing your question…"):
                try:
                    resp = requests.post(
                        f"{api_url}/analysis/",
                        json=payload,
                        timeout=180,
                    )
                    if resp.status_code >= 400:
                        try:
                            detail = resp.json().get("detail") or resp.text
                        except Exception:
                            detail = resp.text
                        st.session_state._fetch_error = detail
                    else:
                        body = resp.json()
                        st.session_state.results = body
                        _remember_thread_from_response(body)
                except requests.exceptions.ConnectionError:
                    st.session_state._fetch_error = (
                        f"Cannot connect to API at {api_url}. Is the server running?"
                    )
                except requests.exceptions.Timeout:
                    st.session_state._fetch_error = (
                        "Request timed out. The database may not be available."
                    )
                except Exception as e:
                    st.session_state._fetch_error = f"Request failed: {e}"

# Browser-fetch path: one browser POST to /analysis/ via es_fetch component.
fetch_state = st.session_state._fetch_state
if fetch_state is not None:
    request_id = fetch_state["request_id"]
    endpoint = f"{api_url.rstrip('/')}/analysis/"
    payload = fetch_state["payload"]

    result = _ES_FETCH(
        args_json=json.dumps(
            {
                "request_id": request_id,
                "endpoint": endpoint,
                "payload": payload,
            }
        ),
        key=request_id,
        default=None,
    )
    if result is None:
        st.status("Analyzing your question…", expanded=False, state="running")
        st.stop()

    st.session_state._fetch_state = None
    if isinstance(result, dict) and result.get("ok"):
        body = result.get("body")
        st.session_state.results = body
        _remember_thread_from_response(body)
    else:
        detail = (
            (result.get("error") if isinstance(result, dict) else None)
            or ((result.get("body") or {}).get("detail") if isinstance(result, dict) else None)
            or str(result)
        )
        st.session_state._fetch_error = detail
    st.rerun()

if st.session_state._fetch_error:
    st.error(f"❌ {st.session_state._fetch_error}")
    st.session_state._fetch_error = None



# Show results only when the text box still matches the last submitted Ask
input_q = (query or "").strip()
submitted_q = (st.session_state.last_submitted_query or "").strip()
can_show_results = bool(
    st.session_state.results
    and submitted_q
    and input_q == submitted_q
)

if st.session_state.results and submitted_q and input_q != submitted_q and not ask:
    st.info("Question changed — click **Ask** to run a new analysis. Previous answer is hidden.")

# ---------------------------------------------------------------------------
# Display stored results — chat format
# ---------------------------------------------------------------------------
data = st.session_state.results
if not can_show_results:
    st.stop()

q = data.get("query") or st.session_state.last_submitted_query or ""

sql = data.get("sql", {}) or {}
has_sql = bool((sql.get("sql_query") or "").strip())
rows = (data.get("results") or {}).get("rows") or []
nlp = data.get("nlp_response") or ""
total_time = data.get("total_execution_time", 0)
rls = data.get("rls_applied", False)
table_names = (data.get("tables") or {}).get("relevant_tables", [])
graph_json = data.get("graph")
sql_query = sql.get("sql_query", "")
sql_explanation = sql.get("sql_explanation", "")
validation = data.get("sql_validation")

# # User bubble- user question is repeated here 
# with st.chat_message("user"):
#     st.markdown(q)

# Assistant bubble
with st.chat_message("assistant"):
    if not has_sql and nlp:
        st.info(nlp)
    else:
        tabs = st.tabs(["📋 Findings", "📊 Data", "📈 Chart", "💻 SQL"])

        with tabs[0]:
            if nlp:
                st.markdown(nlp)
            if table_names:
                st.markdown(f"**Tables:** `{'`, `'.join(table_names)}`")
            # st.caption(f"⏱ {total_time:.2f}s  {' 🔒 RLS' if rls else ' 🔓 No RLS'}")

        with tabs[1]:
            if rows:
                st.dataframe(rows, use_container_width=True)
                try:
                    import pandas as pd
                    df = pd.DataFrame(rows)
                    csv_buffer = io.StringIO()
                    df.to_csv(csv_buffer, index=False)
                    filename = f"{q[:30].replace(' ', '_').replace('?', '')}_results.csv"
                    st.download_button("📥 Download CSV", data=csv_buffer.getvalue().encode("utf-8"),
                                       file_name=filename, mime="text/csv", use_container_width=True)
                except Exception:
                    pass
            elif has_sql:
                st.info("Query returned no results." + (" (RLS may have filtered all rows)." if rls else ""))
            else:
                st.info("No data returned.")

        with tabs[2]:
            if graph_json and graph_json.get("plotly_json"):
                try:
                    from plotly.io import from_json
                    fig = from_json(json.dumps(graph_json["plotly_json"]))
                    st.plotly_chart(fig, use_container_width=True)
                except Exception:
                    st.info("Chart could not be rendered.")
            else:
                st.info("Insufficient data for chart generation.")

        with tabs[3]:
            if sql_query:
                st.code(sql_query, language="sql")
                if sql_explanation:
                    st.caption(sql_explanation)
                if validation and not validation.get("valid"):
                    for issue in validation.get("issues", []):
                        msg = issue["message"]
                        if rows:
                            st.caption("SQL validation had warnings, but the query ran successfully.")
                            st.warning(f"SQL warning: {msg}")
                        elif issue.get("severity") == "error":
                            st.error(f"SQL issue: {msg}")
                        else:
                            st.warning(f"SQL warning: {msg}")
            else:
                st.info("No SQL query generated.")
