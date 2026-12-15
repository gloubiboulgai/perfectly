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


def readers(model: dict) -> set[str]:
    """Qui lit `model` d'apres le TOML : "*" (tous) ou ses noms de groupes ; vide, l'admin seul."""
    return {"*"} if model.get("public") else {*model.get("groups", []), *model.get("editors", [])}


def grant_set(grants: list[dict]) -> set[tuple[str, str, str]]:
    return {(g["principal_type"], g["principal_id"], g["permission"]) for g in grants}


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

    Un modele de base doit etre declare (avec `meta.hidden = true`) : Open WebUI refuse un modele
    derive a qui ne lit pas sa base, et `only_declared` desactiverait une base non declaree.

    `only_declared` desactive tout autre modele (Ollama, connexions, modeles du workspace) :
    une entree `is_active=false` de meme id le retire de la liste, pour tous les comptes.

    Un `toolIds` inconnu d'Open WebUI arrete tout avant d'ecrire : Open WebUI l'enregistre sans
    erreur, et le chat s'ouvre sans cet outil coche.
    """
    by_id = {m["id"]: m for m in models}
    bases = {m["base_model_id"] for m in models if m.get("base_model_id")}
    if undeclared := sorted(bases - by_id.keys()):
        raise SystemExit(f"modele(s) de base {undeclared} a declarer dans [[models]] (hidden)")
    tool_ids = {t["id"] for t in api.call("GET", "/api/v1/tools/")}
    for model in models:
        if unknown := sorted(set(model.get("meta", {}).get("toolIds", [])) - tool_ids):
            raise SystemExit(
                f"{model['id']} : toolIds {unknown} inconnus ; outils : {sorted(tool_ids)}"
            )
    for model in models:  # `public` dans `meta`, ou base moins ouverte que son derive
        if not (base := by_id.get(model.get("base_model_id", ""))):
            continue
        allowed = readers(base)
        if "*" not in allowed and (missing := readers(model) - allowed):
            who = ", ".join("tous les comptes" if r == "*" else r for r in sorted(missing))
            raise SystemExit(
                f"{model['id']} : sa base {base['id']} n'est pas lisible par {who} "
                "(public, groups ou editors a la racine de son [[models]], pas dans meta)"
            )
    for model in models:
        entry = {k: v for k, v in model.items() if k not in LOCAL_KEYS}
        upsert_model(api, deep_merge(entry, system_prompt(model)), {"meta": {}, "params": {}})
        # /update ignore les droits d'un modele existant : ils ont leur endpoint, qui renvoie
        # ceux enregistres. Un ecart est signale : le modele n'est pas lisible comme declare.
        wanted = access_grants(api, model)
        body = {"id": model["id"], "access_grants": wanted}
        stored = api.try_call("POST", "/api/v1/models/model/access/update", body)
        if stored is not None and grant_set(stored["access_grants"]) != grant_set(wanted):
            print(f"  ! droits de {model['id']} non appliques : {stored['access_grants']}")
        meta = model.get("meta") or {}
        tools = ", ".join(meta.get("toolIds") or []) or "aucun"
        skills = ", ".join(meta.get("skillIds") or []) or "aucun"
        who = ", ".join("tous" if r == "*" else r for r in sorted(readers(model))) or "admin"
        print(f"  model {model['id']} (acces: {who} ; tools: {tools} ; skills: {skills})")
    # Modeles actifs, ceux des connexions compris (un modele desactive n'y est plus).
    active = api.call("GET", "/api/models")["data"]
    ids = [m["id"] for m in active]
    for base in sorted(bases - set(ids)):
        print(f"  ! modele de base {base} absent des connexions ; modeles actifs : {ids}")
    if not only_declared:
        return
    for model in active:
        if model["id"] in by_id:
            continue
        base = {
            "id": model["id"],
            "name": model.get("name") or model["id"],
            "meta": {},
            "params": {},
        }
        upsert_model(api, {"id": model["id"], "is_active": False}, default=base)
        print(f"  model {model['id']} desactive")
