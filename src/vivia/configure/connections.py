"""Connexions `[[connections]]` : OpenAI-compatibles, ou Ollama avec `type = "ollama"`."""

from vivia.configure.client import OpenWebUI
from vivia.settings import settings


def api_key(conn: dict) -> str:
    """La cle nommee par `api_key_env` (.env, champ de `vivia.settings`) ; sans lui, ""."""
    if "api_key_env" not in conn:
        return ""
    key = getattr(settings, conn["api_key_env"], "")
    if not key:
        raise SystemExit(f"{conn['api_key_env']} vide ou absente de vivia.settings (voir .env)")
    return key


def place(urls: list[str], configs: dict, conn: dict) -> int:
    """Ajoute l'URL si elle manque, fusionne sa config ; rend son index."""
    url = conn["url"].rstrip("/")
    if url not in urls:
        urls.append(url)
    i = urls.index(url)
    configs[str(i)] = configs.get(str(i), {}) | conn.get("config", {})
    print(f"  connexion {conn.get('type', 'openai')} {url}")
    return i


def sync_connections(api: OpenWebUI, connections: list[dict]) -> None:
    """Ajoute ou met a jour chaque connexion, reperee par son URL ; les autres restent intactes.

    La liste renvoyee remplace celle d'Open WebUI : une lecture ratee arrete tout, sans quoi les
    connexions non declarees seraient effacees. La cle n'est jamais dans le .toml : `api_key_env`
    nomme la variable qui la contient ; sans lui, la cle en place (saisie dans l'UI) est gardee.
    OpenAI range les cles dans une liste a part, Ollama dans la config de la connexion.
    """
    openai = [c for c in connections if c.get("type", "openai") == "openai"]
    ollama = [c for c in connections if c.get("type") == "ollama"]
    if unknown := [c["url"] for c in connections if c not in openai + ollama]:
        raise SystemExit(f'connexion(s) {unknown} : type = "openai" ou "ollama"')
    if openai:
        current = api.call("GET", "/openai/config")
        urls = list(current.get("OPENAI_API_BASE_URLS") or [])
        keys = list(current.get("OPENAI_API_KEYS") or [])
        configs = dict(current.get("OPENAI_API_CONFIGS") or {})
        for conn in openai:
            i = place(urls, configs, conn)
            if key := api_key(conn):
                keys += [""] * (len(urls) - len(keys))
                keys[i] = key
        body = {"ENABLE_OPENAI_API": True, "OPENAI_API_BASE_URLS": urls,
                "OPENAI_API_KEYS": keys, "OPENAI_API_CONFIGS": configs}  # fmt: skip
        api.try_call("POST", "/openai/config/update", body)
    if ollama:
        current = api.call("GET", "/ollama/config")
        urls = list(current.get("OLLAMA_BASE_URLS") or [])
        configs = dict(current.get("OLLAMA_API_CONFIGS") or {})
        for conn in ollama:
            i = place(urls, configs, conn)
            if key := api_key(conn):
                configs[str(i)]["key"] = key
        body = {"ENABLE_OLLAMA_API": True, "OLLAMA_BASE_URLS": urls, "OLLAMA_API_CONFIGS": configs}
        api.try_call("POST", "/ollama/config/update", body)
