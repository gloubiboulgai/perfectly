"""Usage de l'assistant : les questions de chaque utilisateur, classees par categorie.

Tout vient d'Open WebUI, par l'API admin : les chats (export admin, sans les chats internes, dont
ceux des sous-agents) et les votes (Evaluations). Un vote garde une copie du chat note : les
questions d'un chat supprime depuis comptent aussi. Le vote 👍/👎 d'une reponse, et son
commentaire, vont a la question qu'elle repond. Ne sont pas des questions : les messages qu'Open
WebUI ecrit lui-meme dans un chat (rapport de sous-agent, minuteur). Les chats temporaires, jamais
enregistres, n'y sont pas.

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
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel

from vivia import llm
from vivia.configure.client import OpenWebUI, load_config
from vivia.settings import settings

STORE = Path("artifacts/usage")
PROMPTS = "src/vivia/usage/prompts"
# L'ordre des colonnes du rapport. Une categorie se decrit dans prompts/system.j2.
Categorie = Literal[
    "donnees", "structure", "documentation", "flux", "lignage", "impact", "incident", "sql", "autre"
]  # fmt: skip
CATEGORIES: tuple[str, ...] = get_args(Categorie)
EXEMPLES = 5  # questions montrees par categorie, les plus recentes
VOTES = {1: "👍", -1: "👎"}


class Classement(BaseModel):
    categorie: Categorie


@dataclass
class Question:
    user: str  # id Open WebUI
    chat: str
    date: datetime
    text: str
    model: str
    vote: int = 0  # celui de sa reponse : 1 (👍), -1 (👎), 0 sans vote
    comment: str = ""  # du vote
    category: str = ""


def clean(content: object) -> str:
    """Le texte d'un message sur une ligne : une chaine, ou les parties texte d'une liste."""
    if isinstance(content, list):
        content = " ".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return " ".join(content.split()) if isinstance(content, str) else ""


def votes(feedbacks: list[dict]) -> dict[str, dict]:
    """Le dernier vote 👍/👎 de chaque reponse notee, par id de message. Open WebUI garde aussi
    des brouillons sans note, ignores."""
    found = {}
    for feedback in sorted(feedbacks, key=lambda f: f.get("updated_at") or 0):
        data, meta = feedback.get("data") or {}, feedback.get("meta") or {}
        if str(data.get("rating")) in ("1", "-1") and meta.get("message_id"):
            found[meta["message_id"]] = data
    return found


def openwebui_questions(chats: list[dict], voted: dict[str, dict]) -> list[Question]:
    """Les messages ecrits par les utilisateurs, avec le vote (`voted`) de leur derniere reponse
    notee. Ecartes, marques `meta.internal` : les chats internes (sous-agents, notes), que l'export
    omet mais pas la copie d'un vote, et les messages qu'Open WebUI ajoute a un chat."""
    found = []
    for chat in chats:
        if (chat.get("meta") or {}).get("internal"):
            continue
        messages = chat["chat"]["history"]["messages"]
        for message in messages.values():
            text = clean(message.get("content"))
            if message.get("role") != "user" or (message.get("meta") or {}).get("internal"):
                continue
            if not text:  # image seule
                continue
            children = message.get("childrenIds", [])
            replies = [messages[c] for c in children if c in messages]
            vote = next((voted[c] for c in reversed(children) if c in voted), {})
            # En secondes, ou en millisecondes si le client l'a envoye ainsi.
            t = message.get("timestamp") or chat["created_at"]
            found.append(
                Question(
                    user=message.get("user_id") or chat["user_id"],
                    chat=chat["id"],
                    date=datetime.fromtimestamp(t / 1000 if t > 10_000_000_000 else t).astimezone(),
                    text=text,
                    model=next((r["model"] for r in replies if r.get("model")), ""),
                    vote=int(vote.get("rating") or 0),
                    comment=clean(vote.get("comment") or vote.get("reason")),
                )
            )
    return found


def merge(questions: list[Question]) -> list[Question]:
    """Une question par chat et par texte, la premiere posee : une question renvoyee telle
    quelle, ou vue dans un chat et dans la copie d'un vote, ne compte qu'une fois. Triees par
    date."""
    unique: dict[tuple[str, str], Question] = {}
    for question in sorted(questions, key=lambda q: q.date):
        unique.setdefault((question.chat, question.text), question)
    return list(unique.values())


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


def thumbs(asked: list[Question]) -> list[str]:
    """Les cellules 👍 et 👎 de ces questions, vides a zero."""
    return [str(sum(q.vote == vote for q in asked) or "") for vote in VOTES]


def report(questions: list[Question], users: dict[str, dict]) -> str:
    """Le rapport Markdown : par utilisateur, par categorie, puis des exemples de chacune."""
    by_user: dict[str, list[Question]] = {}
    for question in questions:
        by_user.setdefault(question.user, []).append(question)
    up, down = (sum(q.vote == vote for q in questions) for vote in VOTES)
    lines = [
        "# Usage de l'assistant",
        "",
        f"{len(questions)} questions de {len(by_user)} utilisateurs, du "
        f"{questions[0].date:%d/%m/%Y} au {questions[-1].date:%d/%m/%Y}, classees par "
        f"`{settings.USAGE_MODEL}`. Reponses notees : {up} 👍, {down} 👎.",
        "",
        "## Par utilisateur",
        "",
        "| utilisateur | groupes | questions | chats | jours | premiere | derniere | modeles | "
        + " | ".join([*VOTES.values(), *CATEGORIES])
        + " |",
        "|" + "---|" * (8 + len(VOTES) + len(CATEGORIES)),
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
            *thumbs(asked),
            *(str(counts[c] or "") for c in CATEGORIES),
        ]
        lines.append("| " + " | ".join(cells) + " |")

    lines += ["", "## Par categorie", "",
              "| categorie | questions | part | utilisateurs | 👍 | 👎 |",
              "|---|---|---|---|---|---|"]  # fmt: skip
    for category in CATEGORIES:
        asked = [q for q in questions if q.category == category]
        cells = [category, str(len(asked)), f"{len(asked) / len(questions):.0%}",
                 str(len({q.user for q in asked})), *thumbs(asked)]  # fmt: skip
        lines.append("| " + " | ".join(cells) + " |")

    lines += ["", "## Exemples, les plus recents"]
    for category in CATEGORIES:
        asked = [q for q in questions if q.category == category][-EXEMPLES:]
        if asked:
            lines += ["", f"### {category}", ""]
            lines += [
                f"- {q.date:%d/%m/%Y} · {name(q.user, users)} {VOTES.get(q.vote, '')}".rstrip()
                + f" : {q.text[:200]}"
                for q in asked
            ]
    return "\n".join(lines) + "\n"


def write(questions: list[Question], users: dict[str, dict]) -> None:
    """rapport.md, et questions.csv : une ligne par question, a filtrer ou croiser a volonte."""
    (STORE / "rapport.md").write_text(report(questions, users), encoding="utf-8")
    with (STORE / "questions.csv").open("w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerow(("date", "utilisateur", "email", "groupes", "chat", "modele", "categorie",
                      "vote", "commentaire", "question"))  # fmt: skip
        for q in questions:
            email = users.get(q.user, {}).get("email", "")
            out.writerow((f"{q.date:%Y-%m-%d %H:%M}", name(q.user, users), email,
                          groups(q.user, users), q.chat, q.model, q.category, q.vote or "",
                          q.comment, q.text))  # fmt: skip


def main() -> None:
    argparse.ArgumentParser(prog="vivia-usage", description=__doc__).parse_args()
    cfg = load_config()
    api = OpenWebUI(cfg["openwebui"]["url"], cfg["admin"])
    chats = api.call("GET", "/api/v1/chats/all/db")
    feedbacks = api.call("GET", "/api/v1/evaluations/feedbacks/all/export")
    users = {u["id"]: u for u in api.call("GET", "/api/v1/users/all")["users"]}
    # La copie du chat prise a chaque vote : un chat supprime depuis y est encore.
    copies = [f["snapshot"]["chat"] for f in feedbacks if (f.get("snapshot") or {}).get("chat")]
    print(f"> Open WebUI : {len(chats)} chats, {len(feedbacks)} votes")
    questions = merge(openwebui_questions(chats + copies, votes(feedbacks)))
    if not questions:
        raise SystemExit("aucune question dans Open WebUI")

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
