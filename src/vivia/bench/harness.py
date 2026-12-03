"""Poser une question au candidat : prompt systeme du depot, outils du serveur MCP.

La boucle d'appels d'outils tourne ici, mais les outils sont executes par le serveur MCP lui
meme (`mcp.call_tool`, sans reseau) : le modele recoit la meme validation d'arguments qu'en
production -- un type errone revient en message lisible, pas en erreur Oracle.

`view_skill` est fourni en plus, comme le fait Open WebUI : sans lui le modele appellerait un
outil inexistant, puisque le prompt systeme lui demande de charger un skill avant d'ecrire du
SQL. C'est le seul outil que le serveur MCP ne porte pas.
"""

import asyncio
import json
import re
import time
from functools import cache
from pathlib import Path

import httpx
from fastmcp.exceptions import FastMCPError, NotFoundError
from mcp.types import TextContent

from vivia import llm
from vivia.configure.skills import read_skill, skill_files
from vivia.mcp import mcp
from vivia.settings import settings

PROMPT = Path("src/openwebui/prompts/vivia-dwh.md")
SKILLS = Path("src/openwebui/skills/oracle-elt")
VIEW_SKILL = "view_skill"
VIEW_SKILL_DOC = "Charge un skill de la liste pour y lire les regles detaillees du DWH."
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


@cache
def skills() -> dict[str, str]:
    """Les skills du depot par leur id, comme `make configure` les declare a Open WebUI."""
    return {s["id"]: s["content"] for s in (read_skill(p) for p in skill_files(SKILLS))}


def spec(name: str, description: str, parameters: dict) -> dict:
    """Un outil au format de l'API. La docstring entiere part au modele, comme en production."""
    function = {"name": name, "description": description, "parameters": parameters}
    return {"type": "function", "function": function}


def tools(only: list[str] | None = None) -> list[dict]:
    """Les outils offerts au modele.

    `only` restreint le jeu d'outils, l'autre axe du bench a cote du prompt ; `view_skill`
    reste toujours la, le prompt systeme en depend.
    """
    catalogue = asyncio.run(mcp.list_tools())
    # Un nom mal orthographie passerait inapercu : le modele perdrait ses outils en silence,
    # et la campagne ressemblerait a une regression du prompt.
    if inconnus := set(only or []) - {t.name for t in catalogue}:
        connus = ", ".join(sorted(t.name for t in catalogue))
        raise SystemExit(f"outils inconnus : {', '.join(sorted(inconnus))}\nconnus : {connus}")

    chosen = [t for t in catalogue if only is None or t.name in only]
    specs = [spec(t.name, t.description or "", t.parameters) for t in chosen]
    schema = {
        "type": "object",
        "properties": {"skill_id": {"type": "string", "enum": sorted(skills())}},
        "required": ["skill_id"],
        "additionalProperties": False,
    }
    return [*specs, spec(VIEW_SKILL, VIEW_SKILL_DOC, schema)]


def parse(text: str) -> object:
    """`text` en JSON, ou tel quel s'il n'en est pas : le JSON de campagne n'enchasse pas de
    JSON dans des chaines."""
    try:
        return json.loads(text or "{}")
    except json.JSONDecodeError:
        return text


def call(name: str, arguments: str) -> str:
    """Execute un appel d'outil ; une erreur devient du texte, pour que le modele la lise."""
    try:
        args = json.loads(arguments or "{}")
    except json.JSONDecodeError as err:
        return f"Erreur : arguments JSON invalides pour {name} ({err})."
    if name == VIEW_SKILL:
        skill_id = str(args.get("skill_id", ""))
        return skills().get(skill_id, f"Skill inconnu : '{skill_id}'.")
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


def ask(question: str, model: str, prompt: str, only: list[str] | None = None) -> dict:
    """Un tour complet. `outils` : les appels dans l'ordre, avec leurs arguments, la taille et
    la duree du resultat, et son debut. `arret` : pourquoi la boucle a ete coupee (`limite`,
    `contexte`), None si le modele a conclu seul ; `erreur` : la reponse du serveur dans le
    second cas."""
    specs = tools(only)
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": question}]
    calls: list[dict] = []
    arret, erreur = None, None
    start = time.monotonic()
    try:
        for _ in range(MAX_STEPS):
            message = turn(messages, model, tools=specs)
            if not message.get("tool_calls"):
                break
            for tool_call in message["tool_calls"]:
                name = tool_call["function"]["name"]
                arguments = tool_call["function"].get("arguments") or ""
                debut = time.monotonic()
                result = call(name, arguments)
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
        "latence_s": round(time.monotonic() - start, 2),
    }
