"""Configuration : variables d'environnement, puis `.env` du dossier courant (la racine)."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ORACLE_DSN: str = ""
    ORACLE_USER: str = ""
    ORACLE_PASSWORD: str = ""

    # Endpoints LLM, par label (`local`, `gpu`...) : LLM_<LABEL>_URL, API OpenAI-compatible en
    # /v1, et LLM_<LABEL>_API_KEY s'il demande une cle. Un nouvel endpoint : ces deux champs. Une
    # URL vide : l'endpoint n'est pas configure ici, voir .env. Le bench et la retro-doc designent
    # un modele par `modele@endpoint` (`qwen3:8b@local`), les [[connections]] de vivia.toml un
    # endpoint par son label.
    LLM_LOCAL_URL: str = "http://localhost:11434/v1"  # Ollama de la machine  # NOSONAR
    LLM_GPU_URL: str = ""
    LLM_CLUSTER_URL: str = ""
    LLM_CLUSTER_API_KEY: str = ""
    LLM_OPENROUTER_URL: str = "https://openrouter.ai/api/v1"
    LLM_OPENROUTER_API_KEY: str = ""

    RETRODOC_MODEL: str = "qwen3.6:35b@local"
    # Bench : les modeles interroges directement, sans Open WebUI.
    BENCH_MODEL: str = "qwen3:8b@local"  # le candidat evalue
    BENCH_JUDGE_MODEL: str = "qwen3.6:35b@local"  # le juge, plus fort que le candidat

    def endpoint(self, label: str) -> tuple[str, str]:
        """URL et cle (vide si aucune) de l'endpoint `label`. Une URL vide ou un label inconnu
        arrete tout."""
        name = f"LLM_{label.upper()}"
        if not (url := getattr(self, f"{name}_URL", "")):
            raise SystemExit(f"endpoint LLM `{label}` : {name}_URL vide ou absent (.env)")
        return url, getattr(self, f"{name}_API_KEY", "")


settings = Settings()
