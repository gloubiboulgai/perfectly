"""Entrees de modele : tools, skills, prompt systeme, params, modeles desactives."""

from pathlib import Path
from urllib.parse import quote

from vivia.configure.client import OpenWebUI, access_grants, deep_merge

# Clefs de `[[models]]` qui pilotent `sync_models` au lieu d'etre postees telles quelles.
LOCAL_KEYS = ("public", "groups", "editors", "system_prompt")


def upsert_model(api: OpenWebUI, model: dict, default: dict | None = None) -> None:
    """Cree ou met a jour l'entree de modele `model["id"]` (fusionnee dans l'existante)."""
    query = quote(model["id"], safe="")
    current = api.get(f"/api/v1/models/model?id={query}")
    path = f"/api/v1/models/model/update?id={query}" if current else "/api/v1/models/create"
    api.try_call("POST", path, deep_merge(current or default or {}, model))


def system_prompt(model: dict) -> dict:
    """Le prompt systeme vit dans un Markdown a part, pas dans le TOML : il se relit et se diffe.

    Rendu comme `params.system`, fusionne dans les `params` declares (`function_calling`).
    """
    path = model.get("system_prompt")
    if not path:
        return {}
    return {"params": {"system": Path(path).read_text(encoding="utf-8").strip()}}


def sync_models(api: OpenWebUI, models: list[dict], only_declared: bool = False) -> None:
    """Entrees de modele : porte les toolIds et les params de function calling.

    `base_model_id` cree un modele derive (nom, tools, skills a soi). Seules les clefs declarees
    sont reecrites : une entree reduite a son id, sa base et son nom laisse le reste (prompt,
    knowledge, tools) aux `editors`. Les droits sont remplaces a chaque passage : `public = true`
    (tous), `groups` (lisent), `editors` (lisent et modifient) ; sans eux, l'admin seul.

    `only_declared` desactive tout autre modele (Ollama, connexions, modeles du workspace) :
    une entree `is_active=false` de meme id le retire de la liste, pour tous les comptes. Un
    `base_model_id` reste actif : sans lui, le modele derive est introuvable.
    """
    bases = {m["base_model_id"] for m in models if m.get("base_model_id")}
    for base in bases:  # reactive un modele de base desactive par un `make configure` passe
        if api.get(f"/api/v1/models/model?id={quote(base, safe='')}"):
            upsert_model(api, {"id": base, "is_active": True})
    available = [m["id"] for m in (api.get("/api/models") or {}).get("data", [])]
    for base in bases - set(available):
        print(f"  ! base_model_id {base} absent d'Open WebUI ; modeles disponibles : {available}")
    for model in models:
        entry = {k: v for k, v in model.items() if k not in LOCAL_KEYS}
        upsert_model(api, deep_merge(entry, system_prompt(model)), {"meta": {}, "params": {}})
        # /update ignore les droits d'un modele existant : ils ont leur endpoint.
        grants = {"id": model["id"], "access_grants": access_grants(api, model)}
        api.try_call("POST", "/api/v1/models/model/access/update", grants)
        meta = model.get("meta") or {}
        tools = ", ".join(meta.get("toolIds") or []) or "aucun"
        skills = ", ".join(meta.get("skillIds") or []) or "aucun"
        prompt = model.get("system_prompt") or "aucun"
        print(f"  model {model['id']} (tools: {tools} ; skills: {skills} ; prompt: {prompt})")
    if not only_declared:
        return
    declared = {m["id"] for m in models} | bases
    # /api/models ne liste que les modeles actifs : un modele deja desactive n'y est plus.
    for model in (api.get("/api/models") or {}).get("data", []):
        if model["id"] in declared:
            continue
        base = {
            "id": model["id"],
            "name": model.get("name") or model["id"],
            "meta": {},
            "params": {},
        }
        upsert_model(api, {"id": model["id"], "is_active": False}, default=base)
        print(f"  model {model['id']} desactive")
