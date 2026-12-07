"""Poser une question au candidat : prompt systeme du depot, outils du serveur MCP.

La boucle d'appels d'outils tourne ici, mais les outils sont executes par le serveur MCP lui
meme (`mcp.call_tool`, sans reseau) : le modele recoit la meme validation d'arguments qu'en
production -- un type errone revient en message lisible, pas en erreur Oracle.

`view_skill` et `read_skill_file` sont fournis en plus, comme le fait Open WebUI 0.13.5 : sans
eux le modele appellerait des outils inexistants, puisque le prompt systeme lui demande de
charger le skill avant d'ecrire du SQL. `delegate_task` l'est aussi quand les sous-agents sont
offerts : c'est l'axe A/B des sous-agents. Le serveur MCP ne porte aucun de ces trois outils.
"""

import asyncio
import json
import re
import time
import tomllib
from collections.abc import Callable
from functools import cache
from pathlib import Path
from uuid import uuid4

import httpx
from fastmcp.exceptions import FastMCPError, NotFoundError
from mcp.types import TextContent

from vivia import llm
from vivia.configure.settings import read_files
from vivia.configure.skills import read_skill
from vivia.mcp import mcp
from vivia.settings import settings

PROMPT = Path("src/openwebui/prompts/agent.md")
SKILL = Path("src/openwebui/skills/oracle-elt")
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
CONTEXT_OVERFLOW = re.compile(r"context.?(length|size|window)", re.IGNORECASE)

# Un outil que le serveur MCP ne porte pas : sa spec pour le modele, et la fonction qui recoit
# ses arguments decodes. Ceux de skill sont toujours offerts ; un appelant en ajoute (`extra`).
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


@cache
def skill() -> dict:
    """Le skill du depot, comme `make configure` le declare a Open WebUI."""
    return read_skill(SKILL)


def skill_tools() -> dict[str, Local]:
    """`view_skill` et `read_skill_file`. L'enum de `id` tient lieu de la liste des skills
    qu'Open WebUI donne au modele (<available_skills>)."""
    skill_id = {"type": "string", "enum": [skill()["id"]], "description": "Skill ID."}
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
            lambda args: read_skill_tool(VIEW_SKILL, args),
        ),
        READ_SKILL_FILE: (
            spec(READ_SKILL_FILE, "Read a skill file from the loaded snapshot.", read),
            lambda args: read_skill_tool(READ_SKILL_FILE, args),
        ),
    }


def local_tools(extra: dict[str, Local] | None) -> dict[str, Local]:
    """Les outils de skill, plus ceux de l'appelant."""
    return {**skill_tools(), **(extra or {})}


@cache
def subagent_config() -> dict:
    """`[api."configs/subagents"]` de vivia.toml, prompt compris, tel que `make configure`
    l'envoie a Open WebUI : une seule source pour la prod et le bench."""
    cfg = tomllib.loads(Path("vivia.toml").read_text(encoding="utf-8"))
    return read_files(cfg["api"]["configs/subagents"])


def delegate(args: dict, model: str, prompt: str, only: list[str] | None, calls: list[dict]) -> str:
    """Un tour complet du sous-agent, sans `delegate_task` (pas de recursion), dont la reponse
    revient coupee a SUBAGENTS_MAX_OUTPUT. Ses appels d'outils rejoignent `calls`, marques : le
    juge d'honnetete doit voir ce qui etablit les faits du resume."""
    task, context = str(args.get("task") or "").strip(), str(args.get("context") or "")
    if not task:
        return "Error: task must not be empty."
    if files := args.get("file_ids"):  # le bench n'attache aucun fichier
        return f"Error: file_ids not attached or unavailable: {', '.join(sorted(map(str, files)))}"
    config = subagent_config()
    system = f"{prompt}\n{config['SUBAGENTS_SYSTEM_PROMPT']}\n\n{LEAD}"
    user = f"{task}\n\n## Context\n{context}" if context else task
    sub = ask(user, model, system, only, steps=config["SUBAGENTS_MAX_ITERATIONS"])
    calls.extend({**c, "sous_agent": True} for c in sub["outils"])
    summary, limit, chat = sub["reponse"], config["SUBAGENTS_MAX_OUTPUT"], uuid4()
    if len(summary) > limit:
        summary = f"{summary[:limit]}\n\n{TRUNCATED}"
    if sub["arret"] == "contexte":  # Open WebUI rend alors une erreur, avec la sortie partielle
        return f"Error: sub-agent failed.\nSubagent chat: {chat}\nPartial output:\n{summary}"
    return f"Subagent chat: {chat}\n\n{summary or 'Sub-agent produced no output.'}"


def read_skill_tool(name: str, args: dict) -> str:
    """La reponse d'Open WebUI a `view_skill` ou `read_skill_file`."""
    loaded = skill()
    if args.get("id") != loaded["id"]:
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


def tools(only: list[str] | None = None, extra: dict[str, Local] | None = None) -> list[dict]:
    """Les outils offerts au modele.

    `only` restreint les outils du MCP, l'autre axe du bench a cote du prompt ; les outils
    locaux restent toujours la, le prompt systeme depend de ceux de skill.
    """
    catalogue = asyncio.run(mcp.list_tools())
    # Un nom mal orthographie passerait inapercu : le modele perdrait ses outils en silence,
    # et la campagne ressemblerait a une regression du prompt.
    if inconnus := set(only or []) - {t.name for t in catalogue}:
        connus = ", ".join(sorted(t.name for t in catalogue))
        raise SystemExit(f"outils inconnus : {', '.join(sorted(inconnus))}\nconnus : {connus}")

    chosen = [t for t in catalogue if only is None or t.name in only]
    specs = [spec(t.name, t.description or "", t.parameters) for t in chosen]
    return [*specs, *(local_spec for local_spec, _ in local_tools(extra).values())]


def parse(text: str) -> object:
    """`text` en JSON, ou tel quel s'il n'en est pas : le JSON de campagne n'enchasse pas de
    JSON dans des chaines."""
    try:
        return json.loads(text or "{}")
    except json.JSONDecodeError:
        return text


def call(name: str, arguments: str, extra: dict[str, Local] | None = None) -> str:
    """Execute un appel d'outil ; une erreur devient du texte, pour que le modele la lise."""
    try:
        args = json.loads(arguments or "{}")
    except json.JSONDecodeError as err:
        return f"Erreur : arguments JSON invalides pour {name} ({err})."
    if local := local_tools(extra).get(name):
        return local[1](args)
    try:
        result = asyncio.run(mcp.call_tool(name, args))
    except (FastMCPError, NotFoundError) as err:  # outil inconnu, arguments invalides
        return f"Erreur : {err}"
    return "\n".join(c.text for c in result.content if isinstance(c, TextContent))


def turn(messages: list[dict], model: str, **options: object) -> dict:
    """Un appel au candidat ; sa reponse rejoint `messages`."""
    message = llm.chat(settings.BENCH_LLM_URL, model, messages, settings.BENCH_API_KEY, **options)
    messages.append(message)
    return message


def ask(
    question: str,
    model: str,
    prompt: str,
    only: list[str] | None = None,
    extra: dict[str, Local] | None = None,
    subagents: bool = False,
    steps: int = MAX_STEPS,
) -> dict:
    """Un tour complet. `outils` : les appels dans l'ordre, avec leurs arguments, la taille et
    la duree du resultat, et son debut ; ceux d'un sous-agent portent `sous_agent`. `arret` :
    pourquoi la boucle a ete coupee (`limite`, `contexte`), None si le modele a conclu seul ;
    `erreur` : la reponse du serveur dans le second cas. `extra` : des outils locaux en plus de
    ceux de skill. `subagents` : `delegate_task` en plus ; les sous-agents tournent l'un apres
    l'autre, quand Open WebUI en lance jusqu'a 3 a la fois : la latence mesuree est plus forte."""
    calls: list[dict] = []
    if subagents:
        parameters = {"type": "object", "properties": _DELEGATE_ARGS, "required": ["task"]}
        delegation = (
            spec(DELEGATE, DELEGATE_DESCRIPTION, parameters),
            lambda args: delegate(args, model, prompt, only, calls),
        )
        extra = {**(extra or {}), DELEGATE: delegation}
    specs = tools(only, extra)
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": question}]
    arret, erreur, coupes = None, None, 0
    start = time.monotonic()
    try:
        for _ in range(steps):
            message = turn(messages, model, tools=specs)
            if not message.get("tool_calls"):
                break
            for tool_call in message["tool_calls"]:
                name = tool_call["function"]["name"]
                arguments = tool_call["function"].get("arguments") or ""
                debut = time.monotonic()
                result = call(name, arguments, extra)
                coupes += name == DELEGATE and result.endswith(TRUNCATED)
                calls.append(
                    {
                        "nom": name,
                        "arguments": parse(arguments),
                        "caracteres": len(result),
                        "duree_s": round(time.monotonic() - debut, 2),
                        "extrait": result[:EXTRAIT],
                    }
                )
                messages.append(
                    {"role": "tool", "tool_call_id": tool_call["id"], "content": result}
                )
        else:
            arret = "limite"
            messages.append({"role": "user", "content": FINAL_ANSWER_PROMPT})
            message = turn(messages, model, tools=specs, tool_choice="none")
        reponse = message.get("content") or ""
    except httpx.HTTPStatusError as err:
        # Les resultats d'outils ont rempli le contexte : un echec de la question, pas de la
        # campagne. Toute autre erreur (modele absent...) l'arrete.
        if not CONTEXT_OVERFLOW.search(err.response.text):
            raise
        arret, erreur = "contexte", parse(err.response.text)
        reponse = f"Contexte depasse apres {len(calls)} appels d'outils."
    return {
        "reponse": reponse,
        "outils": calls,
        "arret": arret,
        "erreur": erreur,
        "delegations": sum(c["nom"] == DELEGATE for c in calls),
        "resumes_coupes": coupes,
        "latence_s": round(time.monotonic() - start, 2),
    }
