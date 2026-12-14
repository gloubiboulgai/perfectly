"""Usage de l'assistant : les questions de chaque utilisateur, classees par categorie.

Les questions viennent d'Open WebUI (tous les chats, par l'export admin) et de Phoenix (les tours
traces par `phoenix_tracing`), qui ajoute ce qu'Open WebUI n'a plus : chats temporaires et chats
supprimes. Ne sont pas des questions : les messages qu'Open WebUI ecrit lui-meme dans un chat
(rapport de sous-agent, minuteur) et les tours des sous-agents, dont la question est la consigne
de l'agent principal.

Un LLM (`USAGE_MODEL`) range chaque question dans une categorie (`Categorie`), avec la question
precedente du meme chat pour comprendre une relance (« et pour 2025 ? »). Idempotent : chaque
classement est garde dans artifacts/usage/classements.json, sous l'empreinte du modele, du prompt
et de la question ; relancer ne classe que les nouvelles questions, puis reecrit questions.csv
(une ligne par question) et rapport.md (par utilisateur, par categorie), a l'identique si rien
n'a change.
"""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, get_args

import httpx
from pydantic import BaseModel

from vivia import llm
from vivia.configure.client import OpenWebUI, load_config
from vivia.settings import settings

STORE = Path("artifacts/usage")
PROMPTS = "src/vivia/usage/prompts"
# Spans de `phoenix_tracing` : la racine d'un tour, et l'appel d'outil qui lance un sous-agent.
TURN, DELEGATION = "open-webui.chat", "tool.delegate_task"
# Ce que `delegate_task` rend au chat principal (Open WebUI 0.13.5, sous-agent au premier plan
# comme dans vivia.toml) : `Subagent chat: <id>`, puis le resume du sous-agent.
SUBAGENT = re.compile(r"Subagent chat: (\S+)")
# L'ordre des colonnes du rapport. Une categorie se decrit dans prompts/system.j2.
Categorie = Literal[
    "donnees", "structure", "documentation", "flux", "lignage", "impact", "incident", "sql", "autre"
]  # fmt: skip
CATEGORIES: tuple[str, ...] = get_args(Categorie)
EXEMPLES = 5  # questions montrees par categorie, les plus recentes


class Classement(BaseModel):
    categorie: Categorie


@dataclass
class Question:
    user: str  # id Open WebUI
    chat: str
    date: datetime
    text: str
    model: str
    source: str  # `openwebui`, ou `phoenix` : absente d'Open WebUI
    category: str = ""


def clean(content: object) -> str:
    """Le texte d'un message sur une ligne : une chaine, ou les parties texte d'une liste."""
    if isinstance(content, list):
        content = " ".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return " ".join(content.split()) if isinstance(content, str) else ""


def openwebui_questions(chats: list[dict]) -> list[Question]:
    """Les messages ecrits par les utilisateurs. L'export admin omet deja les chats internes
    (sous-agents) ; les messages qu'Open WebUI ajoute a un chat portent `meta.internal`."""
    found = []
    for chat in chats:
        messages = chat["chat"]["history"]["messages"]
        for message in messages.values():
            text = clean(message.get("content"))
            if message.get("role") != "user" or (message.get("meta") or {}).get("internal"):
                continue
            if not text:  # image seule
                continue
            replies = [messages[c] for c in message.get("childrenIds", []) if c in messages]
            # En secondes, ou en millisecondes si le client l'a envoye ainsi.
            t = message.get("timestamp") or chat["created_at"]
            found.append(
                Question(
                    user=message.get("user_id") or chat["user_id"],
                    chat=chat["id"],
                    date=datetime.fromtimestamp(t / 1000 if t > 10_000_000_000 else t).astimezone(),
                    text=text,
                    model=next((r["model"] for r in replies if r.get("model")), ""),
                    source="openwebui",
                )
            )
    return found


def phoenix_questions(
    turns: list[dict], delegations: list[dict], known: set[str]
) -> list[Question]:
    """Les tours que l'export d'Open WebUI n'a pas (`known` : ses ids de message), sauf ceux des
    chats de sous-agents, nommes dans la reponse de `delegate_task` au chat principal."""
    subagents = {
        chat
        for span in delegations
        for chat in SUBAGENT.findall(str(span["attributes"].get("output.value", "")))
    }
    found = []
    for span in turns:
        attrs = span["attributes"]
        chat = str(attrs.get("session.id") or span["context"]["trace_id"])
        text = clean(attrs.get("input.value"))
        if attrs.get("openwebui.message.id") in known or chat in subagents or not text:
            continue
        found.append(
            Question(
                user=str(attrs.get("user.id", "")),
                chat=chat,
                date=datetime.fromisoformat(span["start_time"]).astimezone(),
                text=text,
                model=str(attrs.get("llm.model_name", "")),
                source="phoenix",
            )
        )
    return found


def merge(questions: list[Question]) -> list[Question]:
    """Une question par chat et par texte, la premiere posee : une reponse regeneree, ou un tour
    vu dans les deux sources, ne la compte pas deux fois. Triees par date."""
    unique: dict[tuple[str, str], Question] = {}
    for question in sorted(questions, key=lambda q: (q.date, q.source)):
        unique.setdefault((question.chat, question.text), question)
    return list(unique.values())


def spans(endpoint: str, project: str, name: str) -> list[dict]:
    """Les spans `name` du projet Phoenix, toutes pages lues."""
    found: list[dict] = []
    cursor = None
    while True:
        res = httpx.get(
            f"{endpoint.rstrip('/')}/v1/projects/{project}/spans",
            params={"name": name, "limit": 1000, **({"cursor": cursor} if cursor else {})},
            timeout=60,
        )
        res.raise_for_status()
        page = res.json()
        # Un Phoenix plus ancien ignore le filtre `name` et rend tous les spans.
        found += [span for span in page["data"] if span["name"] == name]
        if not (cursor := page.get("next_cursor")):
            return found


def classify(questions: list[Question], cache: dict[str, str]) -> None:
    """Range chaque question (`category`) ; le LLM ne voit que celles absentes de `cache`, qui
    recoit leur classement sous l'empreinte du modele, du prompt et de la question."""
    system = llm.render(PROMPTS, "system.j2")
    previous: dict[str, str] = {}
    prompts = []
    for question in questions:
        user = llm.render(
            PROMPTS, "question.j2", question=question.text, precedente=previous.get(question.chat)
        )
        previous[question.chat] = question.text
        key = json.dumps([settings.USAGE_MODEL, system, user], ensure_ascii=False)
        prompts.append((question, hashlib.sha256(key.encode()).hexdigest()[:16], user))
    todo = len({key for _, key, _ in prompts if key not in cache})
    print(f"> {len(questions)} questions, {todo} a classer par {settings.USAGE_MODEL}")
    done = 0
    for question, key, user in prompts:
        if key not in cache:
            cache[key] = llm.structured(Classement, settings.USAGE_MODEL, system, user).categorie
            done += 1
            print(f"  [{done}/{todo}] {cache[key]:13} {question.text[:80]}")
        question.category = cache[key]


def name(user: str, users: dict[str, dict]) -> str:
    return users.get(user, {}).get("name") or user


def groups(user: str, users: dict[str, dict]) -> str:
    return ", ".join(g["name"] for g in users.get(user, {}).get("groups") or [])


def report(questions: list[Question], users: dict[str, dict]) -> str:
    """Le rapport Markdown : par utilisateur, par categorie, puis des exemples de chacune."""
    by_user: dict[str, list[Question]] = {}
    for question in questions:
        by_user.setdefault(question.user, []).append(question)
    phoenix = sum(q.source == "phoenix" for q in questions)
    lines = [
        "# Usage de l'assistant",
        "",
        f"{len(questions)} questions de {len(by_user)} utilisateurs, du "
        f"{questions[0].date:%d/%m/%Y} au {questions[-1].date:%d/%m/%Y}, dont {phoenix} vues "
        f"seulement dans Phoenix (chat temporaire ou supprime). Classees par "
        f"`{settings.USAGE_MODEL}`.",
        "",
        "## Par utilisateur",
        "",
        "| utilisateur | groupes | questions | chats | jours | premiere | derniere | modeles | "
        + " | ".join(CATEGORIES)
        + " |",
        "|" + "---|" * (8 + len(CATEGORIES)),
    ]
    for user, asked in sorted(by_user.items(), key=lambda u: (-len(u[1]), name(u[0], users))):
        counts = Counter(q.category for q in asked)
        models = Counter(q.model for q in asked if q.model)
        cells = [
            name(user, users),
            groups(user, users),
            str(len(asked)),
            str(len({q.chat for q in asked})),
            str(len({q.date.date() for q in asked})),
            f"{asked[0].date:%d/%m/%Y}",
            f"{asked[-1].date:%d/%m/%Y}",
            ", ".join(m for m, _ in models.most_common()),
            *(str(counts[c] or "") for c in CATEGORIES),
        ]
        lines.append("| " + " | ".join(cells) + " |")

    lines += ["", "## Par categorie", "", "| categorie | questions | part | utilisateurs |"]
    lines.append("|---|---|---|---|")
    for category in CATEGORIES:
        asked = [q for q in questions if q.category == category]
        share = f"{len(asked) / len(questions):.0%}"
        lines.append(f"| {category} | {len(asked)} | {share} | {len({q.user for q in asked})} |")

    lines += ["", "## Exemples, les plus recents"]
    for category in CATEGORIES:
        asked = [q for q in questions if q.category == category][-EXEMPLES:]
        if asked:
            lines += ["", f"### {category}", ""]
            lines += [
                f"- {q.date:%d/%m/%Y} · {name(q.user, users)} : {q.text[:200]}" for q in asked
            ]
    return "\n".join(lines) + "\n"


def write(questions: list[Question], users: dict[str, dict]) -> None:
    """rapport.md, et questions.csv : une ligne par question, a filtrer ou croiser a volonte."""
    (STORE / "rapport.md").write_text(report(questions, users), encoding="utf-8")
    with (STORE / "questions.csv").open("w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerow(("date", "utilisateur", "email", "groupes", "chat", "source", "modele",
                      "categorie", "question"))  # fmt: skip
        for q in questions:
            email = users.get(q.user, {}).get("email", "")
            out.writerow((f"{q.date:%Y-%m-%d %H:%M}", name(q.user, users), email,
                          groups(q.user, users), q.chat, q.source, q.model, q.category,
                          q.text))  # fmt: skip


def main() -> None:
    argparse.ArgumentParser(prog="vivia-usage", description=__doc__).parse_args()
    cfg = load_config()
    api = OpenWebUI(cfg["openwebui"]["url"], cfg["admin"])
    chats = api.call("GET", "/api/v1/chats/all/db")
    users = {u["id"]: u for u in api.call("GET", "/api/v1/users/all")["users"]}
    tracing = next(f for f in cfg["functions"] if f["id"] == "phoenix_tracing")
    project, endpoint = tracing["valves"]["project_name"], cfg["phoenix"]["url"]
    known = {message for chat in chats for message in chat["chat"]["history"]["messages"]}
    turns, delegations = spans(endpoint, project, TURN), spans(endpoint, project, DELEGATION)
    print(f"> Open WebUI : {len(chats)} chats ; Phoenix '{project}' : {len(turns)} tours")
    questions = merge(openwebui_questions(chats) + phoenix_questions(turns, delegations, known))
    if not questions:
        raise SystemExit("aucune question, ni dans Open WebUI ni dans Phoenix")

    STORE.mkdir(parents=True, exist_ok=True)
    path = STORE / "classements.json"
    cache = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    try:
        classify(questions, cache)
    finally:  # un arret garde ce qui est deja classe
        path.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")
    write(questions, users)
    print(f"{STORE / 'rapport.md'}, {STORE / 'questions.csv'}")


if __name__ == "__main__":
    main()
