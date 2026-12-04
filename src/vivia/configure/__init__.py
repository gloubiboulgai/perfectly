"""Applique `vivia.toml` a Open WebUI via son API REST. Idempotent.

Un module par type de ressource ; `main` les applique dans l'ordre des dependances :
les connexions, skills et fonctions existent avant que les modeles ne les referencent.
"""

from vivia.configure.client import OpenWebUI, deep_merge, load_config
from vivia.configure.connections import sync_connections
from vivia.configure.functions import sync_functions
from vivia.configure.models import sync_models, upsert_model
from vivia.configure.settings import sync_api
from vivia.configure.skills import sync_skills
from vivia.configure.users import sync_users

__all__ = [
    "OpenWebUI",
    "deep_merge",
    "main",
    "sync_api",
    "sync_connections",
    "sync_functions",
    "sync_models",
    "sync_skills",
    "sync_users",
    "upsert_model",
]


def main() -> None:
    cfg = load_config()
    api = OpenWebUI(cfg["openwebui"]["url"], cfg["admin"])
    print(f"> {cfg['openwebui']['url']} (admin {cfg['admin']['email']})")

    sync_users(api, cfg.get("users", []), cfg.get("groups", []))
    sync_api(api, cfg.get("api", {}))
    sync_connections(api, cfg.get("connections", []))
    sync_skills(api, cfg.get("skills", []))
    sync_functions(api, cfg.get("functions", []))
    # [model_defaults] sous chaque [[models]], qui l'emporte sur une meme clef.
    models = [deep_merge(cfg.get("model_defaults", {}), m) for m in cfg.get("models", [])]
    sync_models(api, models, cfg["openwebui"].get("only_declared_models", False))
    print("done")


if __name__ == "__main__":
    main()
