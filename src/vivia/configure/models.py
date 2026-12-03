"""Entrees de modele : tools, skills, prompt systeme, params, modeles desactives."""

from pathlib import Path
from urllib.parse import quote

from vivia.configure.client import OpenWebUI, deep_merge
from vivia.configure.skills import PUBLIC_READ

# Clefs de `[[models]]` qui pilotent `sync_models` au lieu d'etre postees telles quelles.
LOCAL_KEYS = ("public", "system_prompt")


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

    `base_model_id` cree un modele derive (nom, tools, skills a soi) ; `public = true` le
    rend visible de tous les comptes, sinon seul l'admin le voit.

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
        grants = {"access_grants": PUBLIC_READ} if model.get("public") else {}
        entry = {k: v for k, v in model.items() if k not in LOCAL_KEYS} | grants
        upsert_model(api, deep_merge(entry, system_prompt(model)))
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
        if model["id"] in declared or model.get("owned_by") == "arena":
            continue  # l'arene se coupe par sa config (evaluations/config)
        base = {
            "id": model["id"],
            "name": model.get("name") or model["id"],
            "meta": {},
            "params": {},
        }
        upsert_model(api, {"id": model["id"], "is_active": False}, default=base)
        print(f"  model {model['id']} desactive")
