"""Configuration de l'application : une seule classe, lue dans l'environnement puis dans `.env`.

Les valeurs viennent des variables d'environnement (conteneurs) ou du `.env` du dossier courant
(la racine du depot, d'ou tout se lance). Le nom d'un champ est celui de la variable, en
minuscules : `oracle_dsn` <- `ORACLE_DSN`. Les identifiants Oracle sont verifies a la connexion,
pas ici, pour que les outils sans base (lineage, rendu) demarrent sans eux.
"""

from functools import cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # DWH Oracle, compte en lecture seule.
    oracle_dsn: str = ""
    oracle_user: str = ""
    oracle_password: SecretStr = SecretStr("")
    oracle_call_timeout_ms: int = 30_000
    oracle_max_rows: int = 500

    # Serveur MCP.
    port: int = 8000

    # Retro-doc : LLM OpenAI-compatible (Ollama, vLLM).
    retrodoc_llm_url: str = "http://localhost:11434/v1"
    retrodoc_model: str = "qwen3.6:35b"

    # Cle de la connexion `[[connections]]` de vivia.toml (`api_key_env`), poussee dans Open WebUI.
    llm_gateway_api_key: SecretStr = SecretStr("")


@cache
def get_settings() -> Settings:
    return Settings()
