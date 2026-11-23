"""Connexions OpenAI-compatibles `[[connections]]` : URL + cle lue dans `vivia.settings`."""

from pydantic import SecretStr

from vivia.configure.client import OpenWebUI
from vivia.settings import get_settings


def sync_connections(api: OpenWebUI, connections: list[dict]) -> None:
    """Ajoute ou met a jour chaque connexion, reperee par son URL ; les autres restent intactes.

    La cle n'est jamais dans le .toml : `api_key_env` nomme la variable qui la contient (.env),
    qui doit etre un champ de `vivia.settings.Settings`.
    """
    if not connections:
        return
    current = api.get("/openai/config") or {}
    urls = list(current.get("OPENAI_API_BASE_URLS") or [])
    keys = list(current.get("OPENAI_API_KEYS") or [])
    keys += [""] * (len(urls) - len(keys))
    configs = dict(current.get("OPENAI_API_CONFIGS") or {})
    for conn in connections:
        secret = getattr(get_settings(), conn["api_key_env"].lower(), None)
        key = secret.get_secret_value() if isinstance(secret, SecretStr) else ""
        if not key:
            raise SystemExit(f"{conn['api_key_env']} vide ou absente de vivia.settings (voir .env)")
        url = conn["url"].rstrip("/")
        if url not in urls:
            urls.append(url)
            keys.append("")
        i = urls.index(url)
        keys[i] = key
        configs[str(i)] = configs.get(str(i), {}) | conn.get("config", {})
        print(f"  connexion {url} ({conn['api_key_env']})")
    api.try_call(
        "POST",
        "/openai/config/update",
        {
            "ENABLE_OPENAI_API": True,
            "OPENAI_API_BASE_URLS": urls,
            "OPENAI_API_KEYS": keys,
            "OPENAI_API_CONFIGS": configs,
        },
    )
