"""Configuration : variables d'environnement, puis `.env` du dossier courant (la racine)."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ORACLE_DSN: str = ""
    ORACLE_USER: str = ""
    ORACLE_PASSWORD: str = ""
    RETRODOC_LLM_URL: str = "http://localhost:11434/v1"  # NOSONAR
    RETRODOC_MODEL: str = "qwen3.6:35b"
    # Bench : `modele@endpoint`, l'endpoint nomme dans [bench.endpoints] de vivia.toml.
    BENCH_MODEL: str = "qwen3:8b@local"  # le candidat evalue
    BENCH_JUDGE_MODEL: str = "qwen3.6:35b@local"  # le juge, plus fort que le candidat
    # Cles nommees par `api_key_env` dans vivia.toml ([[connections]], [bench.endpoints]).
    LLM_GATEWAY_API_KEY: str = ""
    OPENROUTER_API_KEY: str = ""  # lue aussi par compose.yaml


settings = Settings()
