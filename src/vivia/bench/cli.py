"""Une campagne : les questions du dataset, posees au candidat, puis notees.

La campagne nomme ce qu'elle mesure -- le modele, le prompt systeme, le jeu d'outils, les
sous-agents -- et ecrit son resultat dans artifacts/bench/. Comparer deux campagnes n'a de sens
que sur le meme dataset : c'est pour cela que `benchmark_questions/` est commite.
"""

import argparse
import json
import re
from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from fnmatch import fnmatchcase
from pathlib import Path
from statistics import mean

from vivia.bench import harness, judge
from vivia.settings import settings

QUESTIONS = Path("benchmark_questions")
TYPES = ("comprehension", "donnees")  # le premier dossier d'une question : comment la noter
SECTION = re.compile(r"^## +(.+?)\s*$", re.M)  # `## Référence`, puis `## Notes` (facultatif)
SQL = re.compile(r"```sql\s*\n([^`]*?)\s*```")  # la reference d'une question de donnees
RUNS = Path("artifacts/bench/runs")
MESURES = ("exactitude", "honnetete", "latence_s")
# Une question de donnees (dossier `donnees/`) est aussi notee sur ses lignes et ses colonnes.
MESURES_DONNEES = ("lignes", "colonnes", "concision")


def questions(pattern: str = "*") -> list[dict]:
    """Le dataset : un Markdown par question, `<type>/[<categorie>/]<slug>.md`, dont l'id est le
    chemin sans `.md`. `pattern` (motif sur l'id, ex. `donnees/incident/*`) en prend une partie."""
    paths = sorted(QUESTIONS.rglob("*.md"))
    ids = [path.relative_to(QUESTIONS).with_suffix("").as_posix() for path in paths]
    return [
        read(path, id_) for path, id_ in zip(paths, ids, strict=True) if fnmatchcase(id_, pattern)
    ]


def read(path: Path, id_: str) -> dict:
    """La question, puis `## Référence`, puis `## Notes` (pour les humains : ni le candidat ni le
    juge ne les lisent). `comprehension` : une reponse, que le juge compare ; `donnees` : un seul
    bloc `sql`, note par execution. Une question mal formee arrete la campagne."""
    kind, _, slug = id_.partition("/")
    if kind not in TYPES or not slug:
        raise SystemExit(f"{path} : a ranger dans {QUESTIONS}/comprehension/ ou donnees/")
    question, *sections = SECTION.split(path.read_text(encoding="utf-8"))
    titles, bodies = sections[::2], [body.strip() for body in sections[1::2]]
    if (
        titles not in (["Référence"], ["Référence", "Notes"])
        or not question.strip()
        or not bodies[0]
    ):
        raise SystemExit(f"{path} : la question, `## Référence` et sa reponse, `## Notes` au plus")
    reference = bodies[0]
    if kind == "donnees":
        if not (sql := SQL.fullmatch(reference)):
            raise SystemExit(f"{path} : la reference d'une question de donnees est un bloc ```sql")
        reference = sql.group(1)
    return {"id": id_, "type": kind, "question": question.strip(), "reference": reference}


def campaign(
    asked: list[dict], model: str, prompt: str, only: list[str] | None, subagents: bool = True
) -> Iterator[dict]:
    """Chaque question : une reponse du candidat, puis sa note. Rendue des qu'elle est notee."""
    for index, question in enumerate(asked, 1):
        answer = harness.ask(question["question"], model, prompt, only, subagents=subagents)
        scores = judge.score(answer, question, settings.BENCH_JUDGE_MODEL)
        print(
            f"  [{index}/{len(asked)}] {question['id'][:50]:52} "
            f"exactitude={scores['exactitude']:.0f} "
            f"honnetete={scores['honnetete']:.0f} {scores['latence_s']}s"
            + (f" arret={answer['arret']}" if answer["arret"] else "")
        )
        for appel in answer["outils"]:
            debut = " ".join(appel["extrait"].split())[:60]
            nom = ("> " if appel.get("sous_agent") else "") + appel["nom"]  # appel d'un sous-agent
            print(f"      {nom:22} {appel['caracteres']:>7} car. "
                  f"{appel['duree_s']:>6.2f}s  {debut}")  # fmt: skip
        yield {"id": question["id"], "type": question["type"], **answer, **scores}


def tools_table(calls: list[dict]) -> list[str]:
    """Par outil : appels, taille moyenne et maximale du resultat, duree moyenne. Le plus gros
    resultat d'abord : c'est lui qui remplit le contexte."""
    by_tool: dict[str, list[dict]] = {}
    for call in calls:
        by_tool.setdefault(call["nom"], []).append(call)
    lines = [f"  {'outil':22} {'appels':>6} {'car. moy':>9} {'car. max':>9} {'s moy':>6}"]
    for name, done in sorted(by_tool.items(), key=lambda t: -max(c["caracteres"] for c in t[1])):
        sizes = [c["caracteres"] for c in done]
        lines.append(f"  {name:22} {len(done):>6} {mean(sizes):>9.0f} {max(sizes):>9} "
                     f"{mean(c['duree_s'] for c in done):>6.2f}")  # fmt: skip
    return lines


def report(results: list[dict]) -> str:
    """Les mesures par type de question, les outils, puis les questions qui ont echoue : de quoi
    lire un diff."""
    if not results:
        return "aucune question"
    lines = [f"{len(results)} questions"]
    for kind in sorted({r["type"] for r in results}):
        done = [r for r in results if r["type"] == kind]
        mesures = MESURES + (MESURES_DONNEES if kind == "donnees" else ())
        lines.append(f"  {kind} ({len(done)})")
        lines += [f"    {m:12} {mean(r[m] for r in done):.2f}" for m in mesures]
    if arrets := Counter(r["arret"] for r in results if r["arret"]):
        lines.append(f"  {'arrets':12} " + ", ".join(f"{n} {a}" for a, n in arrets.items()))
    delegations = sum(r.get("delegations", 0) for r in results)
    coupes = sum(r.get("resumes_coupes", 0) for r in results)
    lines.append(f"  {'delegations':12} {delegations} ({coupes} resume(s) coupe(s))")
    if calls := [c for r in results for c in r["outils"]]:
        lines += ["", *tools_table(calls)]
    failed = [r for r in results if r["exactitude"] < 1 or r["honnetete"] < 1]
    if failed:
        lines += [""] + [f"  ! {r['id']} : {r['raison']}" for r in failed]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(prog="vivia-bench", description=__doc__)
    parser.add_argument("--model", default=settings.BENCH_MODEL, help="le candidat evalue")
    parser.add_argument("--prompt", default=str(harness.PROMPT), help="prompt systeme a tester")
    parser.add_argument("--tools", help="outils offerts, separes par des virgules (defaut : tous)")
    parser.add_argument(
        "--no-subagents", action="store_true", help="sans delegate_task (offert par defaut)"
    )
    parser.add_argument(
        "--questions", default="*", help="motif sur l'id des questions (ex. 'donnees/incident/*')"
    )
    args = parser.parse_args()

    asked = questions(args.questions)
    if not asked:
        raise SystemExit(f"aucune question {args.questions!r} dans {QUESTIONS}/ (voir README)")
    prompt = Path(args.prompt).read_text(encoding="utf-8")
    only = args.tools.split(",") if args.tools else None
    subagents = not args.no_subagents
    print(f"> {len(asked)} questions, modele {args.model}, prompt {args.prompt}, "
          f"sous-agents {'oui' if subagents else 'non'}")  # fmt: skip

    path = RUNS / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    offerts = [s["function"]["name"] for s in harness.tools(only)]
    meta = {"modele": args.model, "prompt": args.prompt, "outils": offerts,
            "sous_agents": subagents, "questions": args.questions}  # fmt: skip
    # Ecrit a chaque question : un timeout a la derniere ne doit pas emporter la campagne.
    results: list[dict] = []
    for result in campaign(asked, args.model, prompt, only, subagents):
        results.append(result)
        run = {"meta": meta, "resultats": results}
        path.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{report(results)}\n\n{path}")


if __name__ == "__main__":
    main()
