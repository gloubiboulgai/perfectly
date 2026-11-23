"""Configuration : variables d'environnement, puis `.env` du dossier courant (la racine)."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    oracle_dsn: str = ""
    oracle_user: str = ""
    oracle_password: str = ""
    retrodoc_llm_url: str = "http://localhost:11434/v1"
    retrodoc_model: str = "qwen3.6:35b"
    llm_gateway_api_key: str = ""  # `api_key_env` de la connexion de vivia.toml


settings = Settings()
