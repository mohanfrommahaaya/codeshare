"""Application configuration"""
import os
from typing import List, Optional
from pydantic_settings import BaseSettings
from pydantic import Field

class Settings(BaseSettings):
    """Application settings"""
    
    # API Settings
    API_V1_STR: str = "/api/v1"
    PROJECT_NAME: str = "Experian Analytics Copilot"
    
    # CORS
    CORS_ORIGINS: List[str] = ["*"]
    
    # Azure OpenAI - Client A (table identification, NLP, SQL explanation)
    ENDPOINT_URL_A: str = Field(default="", env="ENDPOINT_URL_A")
    DEPLOYMENT_NAME_A: str = Field(default="", env="DEPLOYMENT_NAME_A")
    AZURE_OPENAI_API_KEY_A: str = Field(default="", env="AZURE_OPENAI_API_KEY_A")
    
    # Azure OpenAI - Client B (SQL generation, graph code)
    ENDPOINT_URL_B: str = Field(default="", env="ENDPOINT_URL_B")
    DEPLOYMENT_NAME_B: str = Field(default="", env="DEPLOYMENT_NAME_B")
    AZURE_OPENAI_API_KEY_B: str = Field(default="", env="AZURE_OPENAI_API_KEY_B")
    
    # Azure OpenAI - Embedding model (Client C for vector search)
    ENDPOINT_URL_EMBED: str = Field(default="", env="ENDPOINT_URL_EMBED")
    DEPLOYMENT_NAME_EMBED: str = Field(default="text-embedding-3-large", env="DEPLOYMENT_NAME_EMBED")
    AZURE_OPENAI_API_KEY_EMBED: str = Field(default="", env="AZURE_OPENAI_API_KEY_EMBED")
    EMBEDDING_DIMENSIONS: int = Field(default=3072, env="EMBEDDING_DIMENSIONS")
    
    # Database
    FABRIC_SERVER: str = Field(default="", env="FABRIC_SERVER")
    FABRIC_DATABASE: str = Field(default="", env="FABRIC_DATABASE")
    FABRIC_USERNAME: str = Field(default="", env="FABRIC_USERNAME")
    FABRIC_PASSWORD: str = Field(default="", env="FABRIC_PASSWORD")
    DB_DRIVER: str = "ODBC Driver 18 for SQL Server"
    DB_AUTHENTICATION: str = Field(default="ActiveDirectoryPassword", env="DB_AUTHENTICATION")
    
    # Schema & Prompts
    SCHEMA_FOLDER: str = "Schema-JSONs"
    PROMPTS_FILE: str = "prompts.json"
    
    # Row-Level Security Settings
    RLS_ENABLED: bool = Field(default=True, env="RLS_ENABLED")
    ADMIN_USERS: str = Field(default="", env="ADMIN_USERS")
    USER_SECURITY_TABLE: str = Field(default="UserSecurity", env="USER_SECURITY_TABLE")
    MAIN_TABLE_WITH_ORGID: str = Field(default="core5500formdata", env="MAIN_TABLE_WITH_ORGID")
    RLS_CACHE_TTL: int = Field(default=300, env="RLS_CACHE_TTL")
    RLS_POLICY_SOURCE: str = Field(default="fabric", env="RLS_POLICY_SOURCE")
    
    # Azure AI Search settings
    AI_SEARCH_ENDPOINT: str = Field(default="", env="AI_SEARCH_ENDPOINT")
    AI_SEARCH_API_KEY: str = Field(default="", env="AI_SEARCH_API_KEY")
    AI_SEARCH_INDEX_NAME: str = Field(default="experian-metadata", env="AI_SEARCH_INDEX_NAME")
    AI_SEARCH_ENABLED: bool = Field(default=False, env="AI_SEARCH_ENABLED")
    AI_SEARCH_SCORING_PROFILE: str = Field(default="experian_default", env="AI_SEARCH_SCORING_PROFILE")

    # Cosmos DB — conversation memory (Feature 1: save questions + last 10)
    COSMOS_ENABLED: bool = Field(default=False, env="COSMOS_ENABLED")
    COSMOS_ENDPOINT: str = Field(default="", env="COSMOS_ENDPOINT")
    COSMOS_KEY: str = Field(default="", env="COSMOS_KEY")
    COSMOS_DATABASE: str = Field(default="experian-copilot", env="COSMOS_DATABASE")
    COSMOS_CONTAINER: str = Field(default="Conversation", env="COSMOS_CONTAINER")

    # Metadata Catalog settings
    METADATA_CATALOG_FILE: str = Field(default="Schema-JSONs/metadata_catalog.json", env="METADATA_CATALOG_FILE")
    # Per-table split files (production source of truth). If this dir has a tables/ folder,
    # the app loads metadata from it instead of the monolithic catalog file above.
    METADATA_SPLIT_DIR: str = Field(default="output/metadata", env="METADATA_SPLIT_DIR")
    # Where the app reads the metadata from:
    #   "local"   (default) -> read the split files from disk (METADATA_SPLIT_DIR)
    #   "onelake"           -> download the split files from OneLake into RAM at startup, so
    #                          OneLake is the single physical source (no bundled copy to redeploy).
    METADATA_SOURCE: str = Field(default="local", env="METADATA_SOURCE")
    # onelake mode only: re-pull from OneLake every N minutes and hot-swap the in-memory
    # catalog (0 = load once at startup, no background refresh). Match the indexer cadence.
    METADATA_REFRESH_MINUTES: int = Field(default=0, env="METADATA_REFRESH_MINUTES")

    # OneLake (Fabric) indexer settings — Azure-native pull path
    ONELAKE_WORKSPACE_ID: str = Field(default="", env="ONELAKE_WORKSPACE_ID")
    ONELAKE_LAKEHOUSE_ID: str = Field(default="", env="ONELAKE_LAKEHOUSE_ID")
    ONELAKE_FILES_PATH: str = Field(default="Files/metadata-docs", env="ONELAKE_FILES_PATH")
    ONELAKE_ACCOUNT_URL: str = Field(default="https://onelake.dfs.fabric.microsoft.com", env="ONELAKE_ACCOUNT_URL")
    ONELAKE_DATASOURCE_NAME: str = Field(default="onelake-metadata-ds", env="ONELAKE_DATASOURCE_NAME")
    ONELAKE_SKILLSET_NAME: str = Field(default="onelake-embedding-skillset", env="ONELAKE_SKILLSET_NAME")
    ONELAKE_INDEXER_NAME: str = Field(default="onelake-metadata-indexer", env="ONELAKE_INDEXER_NAME")
    ONELAKE_INDEXER_SCHEDULE_MINUTES: int = Field(default=60, env="ONELAKE_INDEXER_SCHEDULE_MINUTES")

    # Defaults for catalog merge / dummy-data scripts (tenant migration)
    DEFAULT_WORKSPACE: str = Field(default="ES_data", env="DEFAULT_WORKSPACE")
    DEFAULT_DEPARTMENT: str = Field(default="hr_compliance", env="DEFAULT_DEPARTMENT")
    DEFAULT_SQL_SCHEMA: str = Field(default="gold", env="DEFAULT_SQL_SCHEMA")
    
    def get_admin_users_list(self) -> List[str]:
        """Parse comma-separated admin users into a list"""
        if not self.ADMIN_USERS:
            return []
        return [email.strip().lower() for email in self.ADMIN_USERS.split(",")]
    
    class Config:
        case_sensitive = True
        env_file = ".env"
        extra = "ignore"

settings = Settings()