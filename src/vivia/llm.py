"""Appels a une API OpenAI-compatible (Ollama, vLLM, passerelle) : un tour brut, ou une reponse
JSON validee par un schema Pydantic. Les prompts sont des templates Jinja d'un dossier.

Partage par la retro-doc et le bench : chacun passe son modele, `modele@endpoint`
(`qwen3:8b@local`), et son dossier de prompts. L'URL et la cle de l'endpoint viennent de
`vivia.settings`.

Avec Ollama, fixer le contexte cote serveur (ex. OLLAMA_CONTEXT_LENGTH=131072) : l'API
OpenAI-compatible ne le transmet pas et le defaut est trop court pour le SQL des flux.
"""

import time
from functools import cache

import httpx
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from pydantic import BaseModel, ValidationError

from vivia.settings import settings

TIMEOUT = 3600
WAITS = (5, 30, 120)  # secondes avant chaque nouvel appel, apres une 5xx, une 429 ou une coupure
RETRIES = 3  # essais pour obtenir un JSON valide ; entre deux, l'erreur repart au modele


def target(model: str) -> tuple[str, str, str]:
    """URL, cle et nom du modele `modele@endpoint` : le nom tel que l'endpoint le sert."""
    name, _, label = model.rpartition("@")
    if not name:
        raise SystemExit(f"modele `{model}` : modele@endpoint attendu (ex. qwen3:8b@local)")
    return *settings.endpoint(label), name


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


def chat(model: str, messages: list[dict], **options: object) -> dict:
    """La reponse de l'API pour `model` (`modele@endpoint`) : le message en
    `choices[0].message`, les tokens en `usage`. `options` : `tools`, `response_format`.

    Une coupure reseau, une 429 ou une 5xx se retente apres chaque attente de `WAITS` ; le
    dernier echec leve, comme toute autre erreur (modele absent, contexte depasse : une 4xx)."""
    url, api_key, name = target(model)
    for wait in (*WAITS, None):
        try:
            res = httpx.post(
                f"{url}/chat/completions",
                json={"model": name, "messages": messages, "temperature": 0, **options},
                headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
                timeout=TIMEOUT,
            )
            res.raise_for_status()
            return res.json()
        except httpx.HTTPError as err:
            status = err.response.status_code if isinstance(err, httpx.HTTPStatusError) else 0
            if wait is None or (400 <= status < 500 and status != 429):
                raise
            print(f"  {model} : {err} -- nouvel essai dans {wait} s")
            time.sleep(wait)
    raise AssertionError("unreachable")


def structured[T: BaseModel](schema: type[T], model: str, system: str, user: str) -> T:
    """Reponse JSON validee par `schema`. Si elle est invalide, l'erreur repart au modele ;
    au dernier essai (`RETRIES`), la `ValidationError` est levee."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    fmt = {
        "type": "json_schema",
        "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()},
    }
    for attempt in range(RETRIES):
        body = chat(model, messages, response_format=fmt)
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
