"""Appels a une API OpenAI-compatible (Ollama, vLLM, passerelle) : un tour brut, ou une reponse
JSON validee par un schema Pydantic. Les prompts sont des templates Jinja d'un dossier.

Partage par la retro-doc et le bench : chacun passe l'URL, la cle et le dossier de prompts
qui sont les siens (URL et cle de l'endpoint designe par son label : `endpoint`).

Avec Ollama, fixer le contexte cote serveur (ex. OLLAMA_CONTEXT_LENGTH=131072) : l'API
OpenAI-compatible ne le transmet pas et le defaut est trop court pour le SQL des flux.
"""

from functools import cache

import httpx
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pydantic import BaseModel, ValidationError

from vivia.settings import settings

TIMEOUT = 3600
RETRIES = 3  # essais pour obtenir un JSON valide ; entre deux, l'erreur repart au modele


def endpoint(label: str) -> tuple[str, str]:
    """URL et cle (vide si aucune) de l'endpoint `label` : LLM_<LABEL>_URL et
    LLM_<LABEL>_API_KEY de `vivia.settings`. Une URL vide ou un label inconnu arrete tout."""
    name = f"LLM_{label.upper()}"
    if not (url := getattr(settings, f"{name}_URL", "")):
        raise SystemExit(f"endpoint LLM `{label}` : {name}_URL vide ou absent de vivia.settings")
    return url, getattr(settings, f"{name}_API_KEY", "")


@cache
def _templates(folder: str) -> Environment:
    """Les templates d'un dossier, charges une fois. Une variable absente leve."""
    return Environment(
        loader=FileSystemLoader(folder),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def render(folder: str, template: str, **data: object) -> str:
    """`folder/template` rendu avec `data` ; `folder` est relatif a la racine du depot."""
    return _templates(folder).get_template(template).render(**data)


def chat(url: str, model: str, messages: list[dict], api_key: str = "", **options: object) -> dict:
    """Le message de l'assistant. `options` : `tools`, `response_format`."""
    res = httpx.post(
        f"{url}/chat/completions",
        json={"model": model, "messages": messages, "temperature": 0, **options},
        headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
        timeout=TIMEOUT,
    )
    res.raise_for_status()
    return res.json()["choices"][0]["message"]


def structured[T: BaseModel](
    schema: type[T], url: str, model: str, system: str, user: str, api_key: str = ""
) -> T:
    """Reponse JSON validee par `schema`. Si elle est invalide, l'erreur repart au modele ;
    au dernier essai (`RETRIES`), la `ValidationError` est levee."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    fmt = {
        "type": "json_schema",
        "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()},
    }
    for attempt in range(RETRIES):
        answer = chat(url, model, messages, api_key, response_format=fmt).get("content") or ""
        try:
            return schema.model_validate_json(answer)
        except ValidationError as err:
            if attempt == RETRIES - 1:
                raise
            messages += [
                {"role": "assistant", "content": answer},
                {"role": "user", "content": f"JSON invalide, corrige-le :\n{err}"},
            ]
    raise AssertionError("unreachable")
