from pydantic_settings import BaseSettings, SettingsConfigDict
from langchain_ollama import ChatOllama, OllamaEmbeddings


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    llm_provider: str = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    ollama_chat_model: str = "qwen3:1.7b"
    ollama_embed_model: str = "nomic-embed-text"

    database_url: str
    jwt_secret_key: str
    jwt_algorithm: str = "HS256"


settings = Settings()


def get_llm(temperature: float = 0.0):
    """Central LLM loader. Easy to swap to a cloud model later."""
    if settings.llm_provider == "ollama":
        return ChatOllama(
            base_url=settings.ollama_base_url,
            model=settings.ollama_chat_model,
            temperature=temperature,
            num_ctx=4096,
        )
    raise ValueError(f"Unsupported LLM provider: {settings.llm_provider}")


def get_embeddings():
    """Central Embedding loader for RAG."""
    if settings.llm_provider == "ollama":
        return OllamaEmbeddings(
            base_url=settings.ollama_base_url,
            model=settings.ollama_embed_model,
        )
    raise ValueError(f"Unsupported embedding provider: {settings.llm_provider}")