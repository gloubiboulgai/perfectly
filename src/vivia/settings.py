"""Configuration : variables d'environnement, puis `.env` du dossier courant (la racine)."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ORACLE_DSN: str = ""
    ORACLE_USER: str = ""
    ORACLE_PASSWORD: str = ""

    # Endpoints LLM, designes par leur label (`local`, `gpu`...) dans le bench, la retro-doc et les
    # [[connections]] de vivia.toml (`vivia.llm.endpoint`) : LLM_<LABEL>_URL, API
    # OpenAI-compatible en /v1, et LLM_<LABEL>_API_KEY s'il demande une cle. Un nouvel endpoint :
    # ces deux champs. Une URL vide : l'endpoint n'est pas configure ici, voir .env.
    LLM_LOCAL_URL: str = "http://localhost:11434/v1"  # Ollama de la machine
    LLM_GPU_URL: str = ""
    LLM_CLUSTER_URL: str = ""
    LLM_CLUSTER_API_KEY: str = ""
    LLM_OPENROUTER_URL: str = "https://openrouter.ai/api/v1"
    LLM_OPENROUTER_API_KEY: str = ""

    RETRODOC_LLM: str = "local"  # label de l'endpoint
    RETRODOC_MODEL: str = "qwen3.6:35b"
    # Bench : l'endpoint interroge directement, sans Open WebUI.
    BENCH_LLM: str = "local"  # label de l'endpoint
    BENCH_MODEL: str = "qwen3:8b"  # le candidat evalue
    BENCH_JUDGE_MODEL: str = "qwen3.6:35b"  # le juge, plus fort que le candidat


settings = Settings()
