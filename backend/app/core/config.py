from functools import lru_cache
import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_DIR = Path(__file__).resolve().parents[3]
# Load .env file from current working directory or parent directories (default behavior)
# This allows flexibility in where the .env file is located
load_dotenv()


class Settings(BaseSettings):
    app_name: str = "Multi-Agent Trip Planner"
    api_prefix: str = "/api"
    frontend_origin: str = "http://localhost:5173"

    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    llm_enabled: bool = True
    openai_agents_sdk_enabled: bool = False

    openweathermap_api_key: str | None = None

    langsmith_tracing: str | None = "true"
    langsmith_api_key: str | None = None
    langsmith_endpoint: str = "https://api.smith.langchain.com"
    langsmith_project: str = "multi-agent-trip-planner"

    tavily_api_key: str | None = None
    serper_api_key: str | None = None
    exchangerate_api_key: str | None = None
    rapidapi_key: str | None = None
    tomtom_api_key: str | None = None
    mongodb_uri: str = "mongodb://localhost:27017/"

    mongo_db_name: str = "trip_planner"
    chroma_path: str = ".chroma"
    reports_dir: str = "reports"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache()
def get_settings() -> Settings:
    """Get cached settings instance loaded from .env file."""
    return Settings()
