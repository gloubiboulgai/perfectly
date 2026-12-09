"""Connexions `[[connections]]` : OpenAI-compatibles, ou Ollama avec `type = "ollama"`."""

from vivia.configure.client import OpenWebUI
from vivia.settings import settings


def place(urls: list[str], configs: dict, conn: dict) -> tuple[int, str]:
    """Ajoute l'URL de l'endpoint si elle manque, fusionne sa config ; rend son index et la cle de
    l'endpoint. L'API Ollama se sert sans le `/v1` de l'URL OpenAI-compatible."""
    url, key = settings.endpoint(conn["endpoint"])
    url = url.rstrip("/")
    if conn.get("type") == "ollama":
        url = url.removesuffix("/v1")
    if url not in urls:
        urls.append(url)
    i = urls.index(url)
    configs[str(i)] = configs.get(str(i), {}) | conn.get("config", {})
    print(f"  connexion {conn.get('type', 'openai')} {conn['endpoint']} : {url}")
    return i, key


def sync_connections(api: OpenWebUI, connections: list[dict]) -> None:
    """Ajoute ou met a jour chaque connexion, designee par le label de son endpoint (`endpoint`)
    et reperee par son URL ; les autres restent intactes.

    La liste renvoyee remplace celle d'Open WebUI : une lecture ratee arrete tout, sans quoi les
    connexions non declarees seraient effacees. URL et cle sont dans `vivia.settings`, jamais dans
    le .toml (`settings.endpoint`) ; sans cle, la cle en place (saisie dans l'UI) est gardee. OpenAI
    range les cles dans une liste a part, Ollama dans la config de la connexion.
    """
    if missing := [c for c in connections if "endpoint" not in c]:
        raise SystemExit(f'connexion(s) {missing} : endpoint = "<label>" (vivia.settings)')
    openai = [c for c in connections if c.get("type", "openai") == "openai"]
    ollama = [c for c in connections if c.get("type") == "ollama"]
    if unknown := [c["endpoint"] for c in connections if c not in openai + ollama]:
        raise SystemExit(f'connexion(s) {unknown} : type = "openai" ou "ollama"')
    if openai:
        current = api.call("GET", "/openai/config")
        urls = list(current.get("OPENAI_API_BASE_URLS") or [])
        keys = list(current.get("OPENAI_API_KEYS") or [])
        configs = dict(current.get("OPENAI_API_CONFIGS") or {})
        for conn in openai:
            i, key = place(urls, configs, conn)
            if key:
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
            i, key = place(urls, configs, conn)
            if key:
                configs[str(i)]["key"] = key
        body = {"ENABLE_OLLAMA_API": True, "OLLAMA_BASE_URLS": urls, "OLLAMA_API_CONFIGS": configs}
        api.try_call("POST", "/ollama/config/update", body)
