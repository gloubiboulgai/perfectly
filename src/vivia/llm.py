"""Appels a une API OpenAI-compatible (Ollama, vLLM, passerelle) : un tour brut, ou une reponse
JSON validee par un schema Pydantic. Les prompts sont des templates Jinja d'un dossier.

Partage par la retro-doc et le bench : chacun passe l'URL, la cle et le dossier de prompts
qui sont les siens (URL et cle lues dans `vivia.settings`).

Avec Ollama, fixer le contexte cote serveur (ex. OLLAMA_CONTEXT_LENGTH=131072) : l'API
OpenAI-compatible ne le transmet pas et le defaut est trop court pour le SQL des flux.
"""

from functools import cache

import httpx
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from pydantic import BaseModel, ValidationError

TIMEOUT = 3600
RETRIES = 3  # essais pour obtenir un JSON valide ; entre deux, l'erreur repart au modele


@cache
def _templates(folder: str) -> Environment:
    """Les templates d'un dossier, charges une fois. Une variable absente leve.
    Echappement HTML pour .html/.xml seulement : les prompts .j2 gardent le SQL tel quel."""
    return Environment(
        loader=FileSystemLoader(folder),
        autoescape=select_autoescape(),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def render(folder: str, template: str, **data: object) -> str:
    """`folder/template` rendu avec `data` ; `folder` est relatif a la racine du depot."""
    return _templates(folder).get_template(template).render(**data)


def chat(url: str, model: str, messages: list[dict], api_key: str = "", **options: object) -> dict:
    """La reponse de l'API : le message en `choices[0].message`, les tokens en `usage`.
    `options` : `tools`, `response_format`."""
    res = httpx.post(
        f"{url}/chat/completions",
        json={"model": model, "messages": messages, "temperature": 0, **options},
        headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
        timeout=TIMEOUT,
    )
    res.raise_for_status()
    return res.json()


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
        body = chat(url, model, messages, api_key, response_format=fmt)
        answer = body["choices"][0]["message"].get("content") or ""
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
