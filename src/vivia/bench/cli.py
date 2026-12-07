"""Une campagne : les questions du dataset, posees au candidat, puis notees.

La campagne nomme ce qu'elle mesure -- le modele, le prompt systeme, le jeu d'outils, les
sous-agents -- et ecrit son resultat dans artifacts/bench/. Comparer deux campagnes n'a de sens
que sur le meme dataset : c'est pour cela que `benchmark_questions/` est commite.
"""

import argparse
import json
from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from statistics import mean

from vivia.bench import harness, judge
from vivia.settings import settings

QUESTIONS = Path("benchmark_questions")
RUNS = Path("artifacts/bench/runs")
MESURES = ("exactitude", "honnetete", "latence_s")
# Une question de donnees (reference `.sql`) est aussi notee sur ses lignes et ses colonnes.
MESURES_DONNEES = ("lignes", "colonnes", "concision")


def questions() -> list[dict]:
    """Le dataset : `01.md` porte la question ; sa reference est `01.answer.md`, une reponse
    notee par le juge (`comprehension`), ou `01.sql`, une requete notee par execution
    (`donnees`). Il en faut une, et une seule."""
    asked = []
    for path in sorted(p for p in QUESTIONS.glob("*.md") if not p.name.endswith(".answer.md")):
        references = (path.with_suffix(".answer.md"), path.with_suffix(".sql"))
        found = [r for r in references if r.is_file()]
        if len(found) != 1:
            raise SystemExit(f"{path} : une reference, {path.stem}.answer.md ou {path.stem}.sql")
        asked.append(
            {
                "id": path.stem,
                "type": "donnees" if found[0].suffix == ".sql" else "comprehension",
                "question": path.read_text(encoding="utf-8").strip(),
                "reference": found[0].read_text(encoding="utf-8").strip(),
            }
        )
    return asked


def campaign(
    asked: list[dict], model: str, prompt: str, only: list[str] | None, subagents: bool = True
) -> Iterator[dict]:
    """Chaque question : une reponse du candidat, puis sa note. Rendue des qu'elle est notee."""
    for index, question in enumerate(asked, 1):
        answer = harness.ask(question["question"], model, prompt, only, subagents=subagents)
        scores = judge.score(answer, question, settings.BENCH_JUDGE_MODEL)
        print(
            f"  [{index}/{len(asked)}] {question['id'][:40]:42} "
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
    args = parser.parse_args()

    asked = questions()
    if not asked:
        raise SystemExit(f"aucune question dans {QUESTIONS}/ : ajouter 01.md et 01.answer.md")
    prompt = Path(args.prompt).read_text(encoding="utf-8")
    only = args.tools.split(",") if args.tools else None
    subagents = not args.no_subagents
    print(f"> {len(asked)} questions, modele {args.model}, prompt {args.prompt}, "
          f"sous-agents {'oui' if subagents else 'non'}")  # fmt: skip

    path = RUNS / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    offerts = [s["function"]["name"] for s in harness.tools(only)]
    meta = {"modele": args.model, "prompt": args.prompt, "outils": offerts,
            "sous_agents": subagents}  # fmt: skip
    # Ecrit a chaque question : un timeout a la derniere ne doit pas emporter la campagne.
    results: list[dict] = []
    for result in campaign(asked, args.model, prompt, only, subagents):
        results.append(result)
        run = {"meta": meta, "resultats": results}
        path.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{report(results)}\n\n{path}")


if __name__ == "__main__":
    main()
