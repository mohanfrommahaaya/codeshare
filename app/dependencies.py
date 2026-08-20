"""FastAPI dependencies"""
from functools import lru_cache
from app.services.llm_service import LLMService
from app.services.database_service import DatabaseService
from app.services.graph_service import GraphService
from app.services.rls_service import RLSService
from app.services.retrieval_pipeline import RetrievalPipeline
from app.services.conversation_service import ConversationService
from app.services.vector_search_service import EmbeddingService


@lru_cache()
def get_retrieval_pipeline() -> RetrievalPipeline:
    return RetrievalPipeline()


@lru_cache()
def get_embedding_service() -> EmbeddingService:
    return EmbeddingService()


@lru_cache()
def get_conversation_service() -> ConversationService:
    return ConversationService(embedding_service=get_embedding_service())


@lru_cache()
def get_llm_service() -> LLMService:
    # Inject the same pipeline used by analysis/tables so SQL context cache is shared
    return LLMService(retrieval_pipeline=get_retrieval_pipeline())


@lru_cache()
def get_database_service() -> DatabaseService:
    return DatabaseService()


@lru_cache()
def get_graph_service() -> GraphService:
    return GraphService()


@lru_cache()
def get_rls_service() -> RLSService:
    db_service = get_database_service()
    return RLSService(db_service)
