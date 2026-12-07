"""Configuration : variables d'environnement, puis `.env` du dossier courant (la racine)."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ORACLE_DSN: str = ""
    ORACLE_USER: str = ""
    ORACLE_PASSWORD: str = ""
    # Optimisation de flux : le compte du bac a sable, seul a ecrire, dans son propre schema.
    SANDBOX_USER: str = ""
    SANDBOX_PASSWORD: str = ""
    RETRODOC_LLM_URL: str = "http://localhost:11434/v1"
    RETRODOC_MODEL: str = "qwen3.6:35b"
    # Bench : l'API OpenAI-compatible interrogee directement, sans Open WebUI.
    BENCH_LLM_URL: str = "http://localhost:11434/v1"
    BENCH_API_KEY: str = ""
    BENCH_MODEL: str = "qwen3:8b"  # le candidat evalue
    BENCH_JUDGE_MODEL: str = "qwen3.6:35b"  # le juge, plus fort que le candidat
    LLM_GATEWAY_API_KEY: str = ""  # `api_key_env` de la connexion de vivia.toml


settings = Settings()
