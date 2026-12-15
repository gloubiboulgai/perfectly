"""Appels a une API OpenAI-compatible (Ollama, vLLM, passerelle) : un tour brut, ou une reponse
JSON validee par un schema Pydantic. Les prompts sont des templates Jinja d'un dossier.

Partage par la retro-doc et le bench : chacun passe son modele, `modele@endpoint`
(`qwen3:8b@local`), et son dossier de prompts. L'URL et la cle de l'endpoint viennent de
`vivia.settings`.

Avec Ollama, fixer le contexte cote serveur (ex. OLLAMA_CONTEXT_LENGTH=131072) : l'API
OpenAI-compatible ne le transmet pas et le defaut est trop court pour le SQL des flux.

Chaque requete est journalisee (`logging`, `vivia.llm`) : sa taille, puis le statut, la duree et
les tokens de chaque tentative ; une erreur, avec le debut de la reponse du serveur, qui dit
souvent d'ou elle vient (passerelle, file d'attente pleine, modele en chargement...).
"""

import json
import logging
import time
from functools import cache

import httpx
from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from pydantic import BaseModel, ValidationError

from vivia.settings import settings

TIMEOUT = 3600
WAITS = (5, 30, 120)  # secondes avant chaque nouvel appel, apres une 5xx, une 429 ou une coupure
RETRIES = 3  # essais pour obtenir un JSON valide ; entre deux, l'erreur repart au modele
EXTRAIT = 2000  # caracteres d'une reponse en erreur gardes dans le journal

log = logging.getLogger(__name__)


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


def failure(err: httpx.HTTPError) -> tuple[int, str]:
    """Le statut d'un echec, 0 pour une coupure reseau (pas de reponse), et son detail : la
    reponse du serveur, ou l'erreur reseau."""
    if isinstance(err, httpx.HTTPStatusError):
        return err.response.status_code, err.response.text
    return 0, f"{type(err).__name__} : {err}"


def transient(status: int) -> bool:
    """Une coupure reseau (0), une 429 ou une 5xx : l'etat du serveur a ce moment, que `chat`
    retente. Une autre 4xx tient a la requete (modele absent, contexte depasse)."""
    return not 400 <= status < 500 or status == 429


def chat(
    model: str, messages: list[dict], deadline: float | None = None, **options: object
) -> dict:
    """La reponse de l'API pour `model` (`modele@endpoint`) : le message en
    `choices[0].message`, les tokens en `usage`. `options` : `tools`, `response_format`.

    Une erreur `transient` se retente apres chaque attente de `WAITS` ; le dernier echec leve,
    comme toute autre erreur (modele absent, contexte depasse : une 4xx).

    `deadline` (horloge de `time.monotonic`) : un essai n'attend pas au-dela, et aucun nouvel
    essai ne la depasserait ; passee, `TimeoutError`."""
    url, api_key, name = target(model)
    payload = {"model": name, "messages": messages, "temperature": 0, **options}
    request = {"modele": model, "url": url, "messages": len(messages),
               "taille": len(json.dumps(payload, ensure_ascii=False))}  # fmt: skip
    log.debug("%s : %s messages, %s car.", model, len(messages), request["taille"], extra=request)
    for tentative, wait in enumerate((*WAITS, None), 1):
        left = TIMEOUT if deadline is None else min(TIMEOUT, deadline - time.monotonic())
        if left <= 0:
            raise TimeoutError(f"{model} : budget de temps depasse")
        start = time.monotonic()
        try:
            res = httpx.post(
                f"{url}/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
                timeout=left,
            )
            res.raise_for_status()
        except httpx.HTTPError as err:
            status, detail = failure(err)
            # Plus le temps d'un nouvel essai, ou l'echeance a coupe celui-ci.
            over = (
                transient(status)
                and deadline is not None
                and time.monotonic() + (wait or 0) >= deadline
            )
            delay = wait if transient(status) and not over else None
            duree = round(time.monotonic() - start, 2)
            log.warning(
                "%s : %s en %.1f s, %s (tentative %d/%d) : %s",
                model, status or "coupure", duree,
                "abandon" if delay is None else f"nouvel essai dans {delay} s",
                tentative, len(WAITS) + 1, " ".join(detail.split())[:200],
                extra={**request, "statut": status, "duree_s": duree, "tentative": tentative,
                       "attente_s": delay, "reponse": detail[:EXTRAIT]},
            )  # fmt: skip
            if over:
                raise TimeoutError(f"{model} : budget de temps depasse") from err
            if delay is None:
                raise
            time.sleep(delay)
            continue
        body = res.json()
        usage = body.get("usage") or {}
        duree = round(time.monotonic() - start, 2)
        log.info("%s : %s en %.1f s, %s tokens", model, res.status_code, duree,
                 usage.get("total_tokens", "?"),
                 extra={"modele": model, "statut": res.status_code, "duree_s": duree,
                        "tentative": tentative, "usage": usage})  # fmt: skip
        return body
    raise AssertionError("unreachable")


def structured[T: BaseModel](
    schema: type[T], model: str, system: str, user: str, deadline: float | None = None
) -> T:
    """Reponse JSON validee par `schema`. Si elle est invalide, l'erreur repart au modele ;
    au dernier essai (`RETRIES`), la `ValidationError` est levee. `deadline` : voir `chat`."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    fmt = {
        "type": "json_schema",
        "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()},
    }
    for attempt in range(RETRIES):
        body = chat(model, messages, deadline, response_format=fmt)
        answer = body["choices"][0]["message"].get("content") or ""
        try:
            return schema.model_validate_json(answer)
        except ValidationError as err:
            log.warning("%s : JSON invalide (essai %d/%d) : %s", model, attempt + 1, RETRIES,
                        " ".join(str(err).split())[:200],
                        extra={"modele": model, "reponse": answer[:EXTRAIT]})  # fmt: skip
            if attempt == RETRIES - 1:
                raise
            messages += [
                {"role": "assistant", "content": answer},
                {"role": "user", "content": f"JSON invalide, corrige-le :\n{err}"},
            ]
    raise AssertionError("unreachable")
