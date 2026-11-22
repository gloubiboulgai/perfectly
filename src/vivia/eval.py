"""Eval de l'agent deploye : dataset Phoenix depuis `eval_questions.toml`, puis experience.

Volontairement naif : la task interroge Open WebUI comme le ferait un utilisateur et les
evaluators sont du code pur (presence de chaines, outil appele, latence). Pas de
LLM-as-judge, pas de notion de reference de reponse.
"""

import argparse
import time
import tomllib
from pathlib import Path
from typing import Any

from phoenix.client import Client

from vivia.configure.client import ROOT, OpenWebUI

QUESTIONS = Path(__file__).with_name("eval_questions.toml")
DATASET = "vivia-explore"


def load_questions(path: Path = QUESTIONS) -> list[dict]:
    """Jeu de questions versionne a cote du code."""
    return tomllib.loads(path.read_text())["questions"]


def examples(questions: list[dict]) -> list[dict]:
    """Questions -> exemples Phoenix : `input` la question, `output` les attentes."""
    return [
        {
            "input": {"question": q["question"]},
            "output": {"attendus": q.get("attendus", []), "outil": q.get("outil", "")},
            "metadata": {"id": q["id"]},
        }
        for q in questions
    ]


# --- task -------------------------------------------------------------------


def ask(api: OpenWebUI, model: str, question: str) -> dict:
    """Pose la question au modele derive d'Open WebUI (ses tools MCP sont deja attaches).

    Les noms d'outils ne sont repris que si la reponse expose `message.tool_calls` ;
    Open WebUI ne le garantit pas, auquel cas `outils` reste vide (voir `outil_attendu`).
    """
    body = {"model": model, "messages": [{"role": "user", "content": question}], "stream": False}
    start = time.monotonic()
    res = api.call("POST", "/api/chat/completions", body)
    latence = time.monotonic() - start
    message = res["choices"][0]["message"]
    calls = message.get("tool_calls") or []
    return {
        "reponse": message.get("content") or "",
        "outils": [c.get("function", {}).get("name", "") for c in calls],
        "latence_s": round(latence, 2),
    }


# --- evaluators -------------------------------------------------------------


def chaines_attendues(output: dict, expected: dict) -> float:
    """Part des chaines attendues presentes dans la reponse, insensible a la casse."""
    attendus = expected.get("attendus") or []
    if not attendus:
        return 1.0
    texte = (output.get("reponse") or "").lower()
    return sum(chaine.lower() in texte for chaine in attendus) / len(attendus)


def outil_attendu(output: dict, expected: dict) -> float:
    """1 si l'outil attendu a ete appele.

    Neutre (1) quand rien n'est attendu ou qu'aucun appel n'est rapporte : une information
    absente de la reponse d'Open WebUI ne doit pas compter comme un echec de l'agent.
    """
    outil = expected.get("outil") or ""
    outils = output.get("outils") or []
    if not outil or not outils:
        return 1.0
    return float(any(outil in nom for nom in outils))


def latence(output: dict) -> float:
    """Secondes du tour : suivi de la distribution, pas un seuil."""
    return float(output.get("latence_s") or 0.0)


EVALUATORS = [chaines_attendues, outil_attendu, latence]


# --- Phoenix ----------------------------------------------------------------


def push(client: Client, questions: list[dict], name: str = DATASET) -> Any:
    """Cree ou rafraichit le dataset : Phoenix en fait une nouvelle version du meme nom."""
    return client.datasets.create_dataset(
        name=name,
        examples=examples(questions),
        dataset_description="Questions d'exploration Oracle (src/vivia/eval_questions.toml)",
    )


def run(client: Client, api: OpenWebUI, model: str, name: str = DATASET) -> Any:
    """Lance l'experience sur la derniere version du dataset."""
    return client.experiments.run_experiment(
        dataset=client.datasets.get_dataset(dataset=name),
        task=lambda input: ask(api, model, input["question"]),
        evaluators=EVALUATORS,
        experiment_name=model,
        timeout=600,
    )


# --- CLI --------------------------------------------------------------------


def default_model(cfg: dict) -> str:
    """Le modele derive declare dans `vivia.toml` (celui qui porte les tools MCP)."""
    models = cfg.get("models", [])
    derived = [m["id"] for m in models if m.get("base_model_id")]
    return (derived or [m["id"] for m in models])[0]


def main() -> None:
    parser = argparse.ArgumentParser(prog="vivia-eval", description=__doc__)
    parser.add_argument(
        "command", choices=["push", "run"], help="push : dataset ; run : experience"
    )
    parser.add_argument("--config", type=Path, default=ROOT / "vivia.toml")
    parser.add_argument("--model", help="defaut : le modele derive de vivia.toml")
    parser.add_argument("--dataset", default=DATASET)
    args = parser.parse_args()

    cfg = tomllib.loads(args.config.read_text())
    client = Client(base_url=cfg.get("phoenix", {}).get("url", "http://127.0.0.1:6006"))

    if args.command == "push":
        push(client, load_questions(), args.dataset)
        print(f"dataset '{args.dataset}' : {len(load_questions())} questions")
        return

    users = args.config.with_name("vivia.users.toml")
    if not users.exists():
        raise SystemExit(f"{users} absent (copier vivia.users.toml.example)")
    cfg |= tomllib.loads(users.read_text())
    api = OpenWebUI(cfg["openwebui"]["url"], cfg["admin"])
    run(client, api, args.model or default_model(cfg), args.dataset)


if __name__ == "__main__":
    main()
