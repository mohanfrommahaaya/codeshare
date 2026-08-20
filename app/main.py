"""
Main FastAPI application
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi import Request
import asyncio
import logging
from dotenv import load_dotenv

from app.core.exceptions import DataSmartException
from app.api.v1.router import api_router
from app.config import settings
from app.core.prompts import PromptManager

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Experian Analytics Copilot",
    description="Natural language to SQL query API with AI-powered insights",
    version="2.0.0",
    docs_url="/docs",
    redoc_url="/redoc"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def startup_event():
    logger.info("=" * 60)
    logger.info("Starting Experian Analytics Copilot...")
    logger.info("=" * 60)

    try:
        prompt_manager = PromptManager()
        prompts = prompt_manager.load_prompts()
        logger.info(f"Loaded {len(prompts)} prompts: {list(prompts.keys())}")
    except FileNotFoundError as e:
        logger.error(f"Failed to load prompts.json: {e}")
    except Exception as e:
        logger.error(f"Unexpected error loading prompts: {e}")

    # Schema for NL→SQL comes from Azure AI Search (not local Schema-JSONs / output/metadata)
    try:
        from app.services.retrieval_pipeline import RetrievalPipeline
        tables = RetrievalPipeline().list_tables()
        logger.info(f"Azure AI Search ready: {len(tables)} table documents indexed")
    except Exception as e:
        logger.warning(f"Azure AI Search check failed (non-fatal): {e}")

    # onelake mode only: periodically re-pull the metadata from OneLake and hot-swap the
    # in-memory catalog, so the app stays fresh without a redeploy/restart.
    global _refresh_task
    if settings.METADATA_SOURCE.lower() == "onelake" and settings.METADATA_REFRESH_MINUTES > 0:
        # _refresh_task = asyncio.create_task(_metadata_refresh_loop())
        logger.info(f"Metadata background refresh every {settings.METADATA_REFRESH_MINUTES} min")

    logger.info(f"Schema folder: {settings.SCHEMA_FOLDER}")
    logger.info(f"Prompts file: {settings.PROMPTS_FILE}")
    logger.info(f"Database: {settings.FABRIC_DATABASE}")
    logger.info(f"Metadata source: {settings.METADATA_SOURCE}")
    logger.info(f"LLM Deployment A (ident/NLP): {settings.DEPLOYMENT_NAME_A}")
    logger.info(f"LLM Deployment B (SQL/graph): {settings.DEPLOYMENT_NAME_B}")
    logger.info(f"Embedding model: {settings.DEPLOYMENT_NAME_EMBED}")
    logger.info(f"Azure AI Search: {'enabled' if settings.AI_SEARCH_ENABLED else 'disabled'}")

    logger.info("=" * 60)
    logger.info("Startup complete - API is ready!")
    logger.info("API Docs: http://localhost:8000/docs")
    logger.info("=" * 60)


_refresh_task = None


# async def _metadata_refresh_loop():
#     """Background loop (onelake mode): every METADATA_REFRESH_MINUTES, re-pull from OneLake
#     and hot-swap the shared catalog. Blocking I/O runs in a thread; failures are logged and
#     the loop keeps going (never crashes the app)."""
#     interval = max(1, settings.METADATA_REFRESH_MINUTES) * 60
#     repo = MetadataRepository()
#     while True:
#         try:
#             await asyncio.sleep(interval)
#             await asyncio.to_thread(repo.refresh)
#         except asyncio.CancelledError:
#             break
#         except Exception as e:
#             logger.warning(f"Metadata refresh loop error (continuing): {e}")


@app.on_event("shutdown")
async def shutdown_event():
    global _refresh_task
    if _refresh_task is not None:
        _refresh_task.cancel()
        _refresh_task = None


app.include_router(api_router, prefix="/api/v1")


@app.exception_handler(DataSmartException)
async def datasmart_exception_handler(request: Request, exc: DataSmartException):
    logger.error(f"ES Exception: {exc.message}")
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.message, "detail": exc.detail}
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled exception: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error", "detail": str(exc)}
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        log_level="info"
    )
