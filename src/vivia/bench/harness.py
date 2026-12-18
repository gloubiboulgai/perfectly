"""Poser une question au candidat : un modele, son prompt systeme, les outils d'un serveur MCP.

La boucle d'appels d'outils tourne ici, mais les outils sont executes par le serveur MCP lui
meme (`call_tool`, sans reseau) : le modele recoit la meme validation d'arguments qu'en
production -- un type errone revient en message lisible, pas en erreur Oracle. Le serveur est
celui du depot par defaut ; un autre jeu d'outils (`vivia_old.mcp.server`) se compare au sien.

`view_skill` et `read_skill_file` sont fournis en plus, sur les skills du candidat (ceux de
vivia.toml par defaut), comme le fait Open WebUI 0.13.5 : sans eux le modele appellerait des
outils inexistants, puisque le prompt systeme lui demande de charger le skill avant d'ecrire du
SQL. `delegate_task` l'est aussi quand les sous-agents sont
offerts : c'est l'axe A/B des sous-agents. Le serveur MCP ne porte aucun de ces trois outils.
"""

import asyncio
import importlib
import json
import logging
import re
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from uuid import uuid4

import httpx
from fastmcp import FastMCP
from fastmcp.exceptions import FastMCPError, NotFoundError
from mcp.types import TextContent

from vivia import llm
from vivia.bench import journal
from vivia.configure.settings import read_files
from vivia.configure.skills import read_skill

PROMPT = Path("src/openwebui/prompts/agent.md")
SERVER = "vivia.mcp.mcp"  # le serveur MCP du depot : chemin Python de l'objet FastMCP
# Les outils de skill d'Open WebUI 0.13.5 (tools/builtin.py) : memes noms, arguments, reponses
# JSON et pages de `read_skill_file` (10 000 caracteres par defaut, 20 000 au plus).
VIEW_SKILL, READ_SKILL_FILE = "view_skill", "read_skill_file"
PAGE, PAGE_MAX = 10_000, 20_000
# Open WebUI en autorise 1024 (CHAT_RESPONSE_MAX_TOOL_CALL_ITERATIONS) : ici, un plafond de
# duree pour la campagne. Atteint, il fait comme Open WebUI : outils coupes, le modele conclut.
MAX_STEPS = 30
# Le texte qu'Open WebUI ajoute a ce moment (utils/tool_calling.py), mot pour mot.
FINAL_ANSWER_PROMPT = (
    "Tool use has stopped for this response. Use the results already available to answer the "
    "user. Explain any unfinished work briefly. Do not request or describe additional tool calls."
)
EXTRAIT = 300  # caracteres du resultat d'un outil gardes dans le JSON de campagne
# Le message varie selon le serveur : vLLM "maximum context length", llama.cpp "context size",
# LiteLLM "ContextWindowExceededError", OpenAI "context_length_exceeded".
CONTEXT_OVERFLOW = re.compile(r"context.?(length|size|window)", re.IGNORECASE)  # NOSONAR

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Candidate:
    """Ce que le bench evalue. `model` : `modele@endpoint` (`qwen3:8b@local`) ; `prompt` : le
    texte du prompt systeme ; `server` : le serveur MCP dont les outils sont offerts, `only` en
    restreint la liste (defaut : tous) ; `subagents` : `delegate_task` en plus. `temperature` 0
    rend deux essais presque identiques, celle de la production mesure la stabilite des
    reponses. `skills` : les dossiers des skills offerts (defaut : ceux de vivia.toml)."""

    model: str
    prompt: str
    server: str = SERVER
    only: list[str] | None = None
    subagents: bool = False
    temperature: float = 0.0
    skills: tuple[str, ...] = field(default_factory=lambda: declared())


# Un outil que le serveur MCP ne porte pas : sa spec pour le modele, et la fonction qui recoit
# ses arguments decodes. `ask` offre ceux de skill et `delegate_task` ; un appelant en ajoute.
Local = tuple[dict, Callable[[dict], str]]

# `delegate_task` d'Open WebUI 0.13.5 (tools/builtin.py, utils/subagents.py), en avant-plan :
# meme spec (sans `model_id`, retire faute de modele de sous-agent declare), meme prompt du
# sous-agent, meme reponse. Ses reglages sont ceux que `make configure` envoie (vivia.toml).
DELEGATE = "delegate_task"
DELEGATE_DESCRIPTION = (
    "Delegate focused work to a parallel sub-agent using the current tools. Do not redo that "
    "work yourself; answer once\nits report is in."
)
TRUNCATED = "[output truncated]"
LEAD = (
    "The lead agent is chat bench. The lead gets your final reply, so put all findings there. "
    "Message it only if you are blocked."
)
_TEXT = {"type": "string"}
_DELEGATE_ARGS = {
    "task": {**_TEXT, "description": "The specific task for the sub-agent to complete"},
    "title": {**_TEXT, "default": "", "description": "A short name for the task, 3 to 6 words"},
    "context": {
        **_TEXT,
        "default": "",
        "description": "Relevant context, decisions, or file paths for the task",
    },
    "file_ids": {
        "type": "array",
        "items": _TEXT,
        "description": "Attached file IDs the sub-agent needs. Use this for images or files;\n"
        "do not put file IDs only in context.",
    },
}


def declared() -> tuple[str, ...]:
    """Les dossiers des `[[skills]]` de vivia.toml : les skills de la prod."""
    cfg = tomllib.loads(Path("vivia.toml").read_text(encoding="utf-8"))
    return tuple(entry["path"] for entry in cfg["skills"])


@cache
def skills(folders: tuple[str, ...]) -> dict[str, dict]:
    """Les skills des dossiers `folders` par id, lus comme `make configure` les declare a Open
    WebUI. Un dossier sans SKILL.md lisible, ou deux skills au meme id, arretent la campagne."""
    found: dict[str, dict] = {}
    for folder in folders:
        try:
            skill = read_skill(Path(folder))
        except (OSError, ValueError, KeyError) as err:
            raise SystemExit(f"skill {folder} illisible ({err}) : un dossier avec son SKILL.md "
                             "et son frontmatter (name, description)") from err  # fmt: skip
        if skill["id"] in found:
            raise SystemExit(f"skill {skill['id']} deux fois dans {', '.join(folders)}")
        found[skill["id"]] = skill
    return found


def skill_tools(folders: tuple[str, ...]) -> dict[str, Local]:
    """`view_skill` et `read_skill_file` sur les skills de `folders` ; sans skill, aucun outil.
    L'enum de `id` tient lieu de la liste des skills qu'Open WebUI donne au modele
    (<available_skills>)."""
    if not folders:
        return {}
    skill_id = {"type": "string", "enum": list(skills(folders)), "description": "Skill ID."}
    file = {
        "id": skill_id,
        "path": {"type": "string", "description": "Relative path within the skill."},
        "offset": {"type": "integer", "description": "Character offset for paging text."},
        "max_chars": {
            "type": "integer",
            "description": "Maximum characters to return, capped by the admin skill content "
            "limit (default 10000).",
        },
    }
    view = {"type": "object", "properties": {"id": skill_id}, "required": ["id"]}
    read = {"type": "object", "properties": file, "required": ["id", "path"]}
    return {
        VIEW_SKILL: (
            spec(VIEW_SKILL, "Read skill instructions and file list.", view),
            lambda args: read_skill_tool(VIEW_SKILL, args, folders),
        ),
        READ_SKILL_FILE: (
            spec(READ_SKILL_FILE, "Read a skill file from the loaded snapshot.", read),
            lambda args: read_skill_tool(READ_SKILL_FILE, args, folders),
        ),
    }


@cache
def subagent_config() -> dict:
    """`[api."configs/subagents"]` de vivia.toml, prompt compris, tel que `make configure`
    l'envoie a Open WebUI : une seule source pour la prod et le bench."""
    cfg = tomllib.loads(Path("vivia.toml").read_text(encoding="utf-8"))
    return read_files(cfg["api"]["configs/subagents"])


def delegate(
    args: dict,
    candidate: Candidate,
    calls: list[dict],
    tokens: list[int],
    deadline: float | None = None,
) -> str:
    """Un tour complet du sous-agent, sans `delegate_task` (pas de recursion), dont la reponse
    revient coupee a SUBAGENTS_MAX_OUTPUT. Ses appels d'outils rejoignent `calls`, marques : le
    juge d'honnetete doit voir ce qui etablit les faits du resume ; ses tokens, `tokens`. Son
    journal porte le role `sous-agent`. `deadline` : celle de la question, qui le contient."""
    task, context = str(args.get("task") or "").strip(), str(args.get("context") or "")
    if not task:
        return "Error: task must not be empty."
    if files := args.get("file_ids"):  # le bench n'attache aucun fichier
        return f"Error: file_ids not attached or unavailable: {', '.join(sorted(map(str, files)))}"
    config = subagent_config()
    system = f"{candidate.prompt}\n{config['SUBAGENTS_SYSTEM_PROMPT']}\n\n{LEAD}"
    user = f"{task}\n\n## Context\n{context}" if context else task
    sub_agent = replace(candidate, prompt=system, subagents=False)
    with journal.context(role="sous-agent"):
        sub = ask(user, sub_agent, steps=config["SUBAGENTS_MAX_ITERATIONS"], deadline=deadline)
    calls.extend({**c, "sous_agent": True} for c in sub["outils"])
    tokens.append(sub["tokens"])
    summary, limit, chat = sub["reponse"], config["SUBAGENTS_MAX_OUTPUT"], uuid4()
    if len(summary) > limit:
        summary = f"{summary[:limit]}\n\n{TRUNCATED}"
    # Contexte depasse, serveur muet, budget epuise : une erreur, avec la sortie partielle, comme
    # Open WebUI pour un sous-agent qui echoue.
    if sub["arret"] in ("contexte", "serveur", "duree"):
        return f"Error: sub-agent failed.\nSubagent chat: {chat}\nPartial output:\n{summary}"
    return f"Subagent chat: {chat}\n\n{summary or 'Sub-agent produced no output.'}"


def read_skill_tool(name: str, args: dict, folders: tuple[str, ...]) -> str:
    """La reponse d'Open WebUI a `view_skill` ou `read_skill_file`, sur les skills de `folders`."""
    loaded = skills(folders).get(str(args.get("id")))
    if loaded is None:
        return json.dumps({"error": f"Skill '{args.get('id')}' not found"})
    files = {f["path"]: f["content"] for f in loaded["files"]}
    if name == VIEW_SKILL:
        listing = [{"path": p, "size": len(c.encode())} for p, c in files.items()]
        result = {"id": loaded["id"], "name": loaded["name"], "content": files["SKILL.md"]}
        return json.dumps(result | {"next_offset": None, "files": listing}, ensure_ascii=False)
    path = str(args.get("path", ""))
    if path not in files:
        return json.dumps({"error": "File not found"})
    start = max(0, int(args.get("offset") or 0))
    end = start + min(PAGE_MAX, max(1, int(args.get("max_chars") or PAGE)))
    page = {
        "content": files[path][start:end],
        "next_offset": end if end < len(files[path]) else None,
    }
    return json.dumps({"path": path, **page}, ensure_ascii=False)


def spec(name: str, description: str, parameters: dict) -> dict:
    """Un outil au format de l'API. La docstring entiere part au modele, comme en production."""
    function = {"name": name, "description": description, "parameters": parameters}
    return {"type": "function", "function": function}


@cache
def server(path: str) -> FastMCP:
    """Le serveur MCP `path`, chemin Python de l'objet (`vivia_old.mcp.server`), importe une
    fois. Deux serveurs cohabitent s'ils vivent dans des paquets distincts."""
    module, _, name = path.rpartition(".")
    try:
        found = getattr(importlib.import_module(module), name)
    except (ImportError, AttributeError, ValueError) as err:
        raise SystemExit(
            f"serveur MCP {path} introuvable ({err}) : chemin Python d'un objet FastMCP "
            f"(ex. {SERVER}), dans un paquet importable (src/ ou PYTHONPATH)"
        ) from err
    if not isinstance(found, FastMCP):
        raise SystemExit(f"{path} n'est pas un serveur FastMCP ({type(found).__name__})")
    return found


def tools(
    only: list[str] | None = None, extra: dict[str, Local] | None = None, path: str = SERVER
) -> list[dict]:
    """Les outils offerts au modele : ceux du serveur `path`, restreints a `only`, puis les
    outils locaux `extra`, toujours offerts."""
    catalogue = asyncio.run(server(path).list_tools())
    # Un nom mal orthographie passerait inapercu : le modele perdrait ses outils en silence,
    # et la campagne ressemblerait a une regression du prompt.
    if inconnus := set(only or []) - {t.name for t in catalogue}:
        connus = ", ".join(sorted(t.name for t in catalogue))
        raise SystemExit(
            f"outils inconnus de {path} : {', '.join(sorted(inconnus))}\nconnus : {connus}"
        )

    chosen = [t for t in catalogue if only is None or t.name in only]
    specs = [spec(t.name, t.description or "", t.parameters) for t in chosen]
    return [*specs, *(local_spec for local_spec, _ in (extra or {}).values())]


def parse(text: str) -> object:
    """`text` en JSON, ou tel quel s'il n'en est pas : le JSON de campagne n'enchasse pas de
    JSON dans des chaines."""
    try:
        return json.loads(text or "{}")
    except json.JSONDecodeError:
        return text


def call(
    name: str, arguments: str, extra: dict[str, Local] | None = None, path: str = SERVER
) -> str:
    """Execute un appel d'outil, local ou du serveur `path` ; une erreur devient du texte, pour
    que le modele la lise."""
    try:
        args = json.loads(arguments or "{}")
    except json.JSONDecodeError as err:
        return f"Erreur : arguments JSON invalides pour {name} ({err})."
    if local := (extra or {}).get(name):
        return local[1](args)
    try:
        result = asyncio.run(server(path).call_tool(name, args))
    except (FastMCPError, NotFoundError) as err:  # outil inconnu, arguments invalides
        return f"Erreur : {err}"
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


def execute(function: dict, extra: dict[str, Local] | None, path: str) -> tuple[dict, str]:
    """Un appel d'outil du modele (`function` : son nom et ses arguments), journalise : sa trace
    pour le JSON de campagne (arguments, taille et duree du resultat, son debut), et le
    resultat."""
    name, arguments = function["name"], function.get("arguments") or ""
    log.debug("%s %s", name, arguments)
    debut = time.monotonic()
    result = call(name, arguments, extra, path)
    done = {
        "nom": name,
        "arguments": parse(arguments),
        "caracteres": len(result),
        "duree_s": round(time.monotonic() - debut, 2),
        "extrait": result[:EXTRAIT],
    }
    log.info("%s : %d car. en %.2f s  %s", name, len(result), done["duree_s"],
             " ".join(done["extrait"].split())[:80], extra=done)  # fmt: skip
    return done, result


def turn(
    messages: list[dict],
    candidate: Candidate,
    tokens: list[int],
    deadline: float | None,
    **options: object,
) -> dict:
    """Un appel au candidat, sur son endpoint, avant `deadline` ; sa reponse rejoint `messages`,
    ses tokens (entree et sortie) `tokens`, 0 si le serveur ne renvoie pas `usage`."""
    options = {"temperature": candidate.temperature, **options}
    body = llm.chat(candidate.model, messages, deadline=deadline, **options)
    message = body["choices"][0]["message"]
    messages.append(message)
    tokens.append((body.get("usage") or {}).get("total_tokens", 0))
    return message


def ask(
    question: str,
    candidate: Candidate,
    extra: dict[str, Local] | None = None,
    steps: int = MAX_STEPS,
    deadline: float | None = None,
) -> dict:
    """Un tour complet. `outils` : les appels dans l'ordre, avec leurs arguments, la taille et
    la duree du resultat, et son debut ; ceux d'un sous-agent portent `sous_agent`. `arret` :
    pourquoi la boucle a ete coupee (`limite`, `contexte`, `serveur` : pas de reponse apres les
    nouveaux essais de `llm.chat`, `duree` : `deadline` passee, l'appel en cours coupe), None si
    le modele a conclu seul ; `erreur` : la reponse du serveur pour `contexte` et `serveur`.
    `tokens` : ceux de chaque appel au modele, entree et sortie, sous-agents compris. `extra` :
    des outils locaux en plus de ceux de skill du candidat. Les sous-agents tournent l'un apres
    l'autre, quand Open WebUI en lance jusqu'a 3 a la fois : la latence mesuree est plus forte."""
    calls: list[dict] = []
    tokens: list[int] = []
    extra = {**skill_tools(candidate.skills), **(extra or {})}
    if candidate.subagents:
        parameters = {"type": "object", "properties": _DELEGATE_ARGS, "required": ["task"]}
        extra[DELEGATE] = (
            spec(DELEGATE, DELEGATE_DESCRIPTION, parameters),
            lambda args: delegate(args, candidate, calls, tokens, deadline),
        )
    specs = tools(candidate.only, extra, candidate.server)
    system = {"role": "system", "content": candidate.prompt}
    messages = [system, {"role": "user", "content": question}]
    arret, erreur, coupes = None, None, 0
    start = time.monotonic()
    try:
        for etape in range(1, steps + 1):
            with journal.context(etape=etape):
                message = turn(messages, candidate, tokens, deadline, tools=specs)
                if not message.get("tool_calls"):
                    break
                for tool_call in message["tool_calls"]:
                    done, result = execute(tool_call["function"], extra, candidate.server)
                    coupes += done["nom"] == DELEGATE and result.endswith(TRUNCATED)
                    calls.append(done)
                    messages.append(
                        {"role": "tool", "tool_call_id": tool_call["id"], "content": result}
                    )
        else:
            arret = "limite"
            log.warning("%d etapes : outils coupes, le modele conclut", steps)
            messages.append({"role": "user", "content": FINAL_ANSWER_PROMPT})
            message = turn(messages, candidate, tokens, deadline, tools=specs, tool_choice="none")
        reponse = message.get("content") or ""
    except TimeoutError:
        # Comme une erreur du serveur : la question echoue, pas la campagne.
        arret, reponse = "duree", f"Budget de temps depasse apres {len(calls)} appels d'outils."
        log.warning("arret %s : %s", arret, reponse)
    except httpx.HTTPError as err:
        # Les resultats d'outils ont rempli le contexte, ou le serveur ne repond plus (503...) :
        # un echec de la question, pas de la campagne. Toute autre erreur (modele absent...)
        # l'arrete.
        status, detail = llm.failure(err)
        if CONTEXT_OVERFLOW.search(detail):
            arret, reponse = "contexte", f"Contexte depasse apres {len(calls)} appels d'outils."
        elif llm.transient(status):
            arret = "serveur"
            reponse = (
                f"Pas de reponse du modele ({status or 'coupure'}) apres {len(calls)} appels "
                "d'outils."
            )
        else:
            raise
        erreur = parse(detail)
        log.warning("arret %s : %s", arret, reponse)
    return {
        "reponse": reponse,
        "outils": calls,
        "arret": arret,
        "erreur": erreur,
        "delegations": sum(c["nom"] == DELEGATE for c in calls),
        "resumes_coupes": coupes,
        "tokens": sum(tokens),
        "latence_s": round(time.monotonic() - start, 2),
    }
