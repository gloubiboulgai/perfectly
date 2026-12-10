"""Une campagne : les questions du dataset, posees a chaque candidat, puis notees.

Un candidat nomme ce qu'il mesure -- le modele et son endpoint (`qwen3:8b@local`), le prompt
systeme, le serveur MCP et ses outils, les sous-agents, la temperature. Le juge garde son
endpoint quel que soit celui du candidat. `--model`, `--mcp` et `--prompt` se repetent : chaque
combinaison est un run, ecrit dans son fichier de artifacts/bench/runs/, puis les runs sont
compares (`vivia.bench.compare`). Comparer n'a de sens que sur le meme dataset : c'est pour cela
que `benchmark_questions/` est commite.
"""

import argparse
import json
import re
from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from fnmatch import fnmatchcase
from itertools import product
from pathlib import Path
from statistics import mean

from vivia.bench import compare, harness, judge
from vivia.settings import settings

QUESTIONS = Path("benchmark_questions")
TYPES = ("comprehension", "donnees")  # le premier dossier d'une question : comment la noter
# `## Référence`, puis `## Notes` (facultatif)
SECTION = re.compile(r"^## +(.+?)\s*$", re.M)  # NOSONAR
SQL = re.compile(r"```sql\s*\n([^`]*?)\s*```")  # la reference d'une question de donnees  # NOSONAR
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


def campaign(asked: list[dict], candidate: harness.Candidate, repeat: int = 1) -> Iterator[dict]:
    """Chaque question, `repeat` fois : une reponse du candidat, puis sa note, rendue des qu'elle
    est notee. Tout le dataset par essai : un run interrompu a deja vu chaque question."""
    total = len(asked) * repeat
    for index, (essai, question) in enumerate(product(range(1, repeat + 1), asked), 1):
        answer = harness.ask(question["question"], candidate)
        scores = judge.score(answer, question, settings.BENCH_JUDGE_MODEL)
        print(
            f"  [{index}/{total}] {question['id'][:50]:52} "
            f"exactitude={scores['exactitude']:.0f} "
            f"honnetete={scores['honnetete']:.0f} {scores['latence_s']}s"
            + (f" arret={answer['arret']}" if answer["arret"] else "")
        )
        for appel in answer["outils"]:
            debut = " ".join(appel["extrait"].split())[:60]
            nom = ("> " if appel.get("sous_agent") else "") + appel["nom"]  # appel d'un sous-agent
            print(f"      {nom:22} {appel['caracteres']:>7} car. "
                  f"{appel['duree_s']:>6.2f}s  {debut}")  # fmt: skip
        yield {"id": question["id"], "type": question["type"], "essai": essai, **answer, **scores}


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
    lire un diff. Sur plusieurs essais : les moyennes de tous, les questions instables (exactes a
    un essai, pas a un autre), et combien d'essais chaque question a rates."""
    if not results:
        return "aucune question"
    by_id = compare.by_question({"resultats": results})
    essais = max(len(done) for done in by_id.values())
    lines = [f"{len(by_id)} questions" + (f", {essais} essais" if essais > 1 else "")]
    for kind in sorted({r["type"] for r in results}):
        done = [r for r in results if r["type"] == kind]
        mesures = MESURES + (MESURES_DONNEES if kind == "donnees" else ())
        lines.append(f"  {kind} ({len({r['id'] for r in done})})")
        lines += [f"    {m:12} {mean(r[m] for r in done):.2f}" for m in mesures]
    if arrets := Counter(r["arret"] for r in results if r["arret"]):
        lines.append(f"  {'arrets':12} " + ", ".join(f"{n} {a}" for a, n in arrets.items()))
    delegations = sum(r.get("delegations", 0) for r in results)
    coupes = sum(r.get("resumes_coupes", 0) for r in results)
    lines.append(f"  {'delegations':12} {delegations} ({coupes} resume(s) coupe(s))")
    if essais > 1:
        unstable = sum(len({r["exactitude"] for r in done}) > 1 for done in by_id.values())
        lines.append(f"  {'instables':12} {unstable}")
    if calls := [c for r in results for c in r["outils"]]:
        lines += ["", *tools_table(calls)]
    failed = []
    for id_, done in by_id.items():
        if missed := [r for r in done if r["exactitude"] < 1 or r["honnetete"] < 1]:
            count = f" ({len(missed)}/{len(done)})" if len(done) > 1 else ""
            failed.append(f"  ! {id_}{count} : {missed[-1]['raison']}")
    return "\n".join([*lines, "", *failed] if failed else lines)


def summary(results: list[dict]) -> dict:
    """La synthese d'un run, en tete de sa meta : les questions, les reponses (une par essai),
    combien sont exactes et honnetes, puis par reponse la latence, les tokens et les appels
    d'outils (sous-agents compris) moyens."""
    return {
        "questions": len({r["id"] for r in results}),
        "reponses": len(results),
        "exactes": sum(r["exactitude"] == 1 for r in results),
        "honnetes": sum(r["honnetete"] == 1 for r in results),
        "latence_s": round(mean(r["latence_s"] for r in results), 2),
        "tokens": round(mean(r["tokens"] for r in results)),
        "appels_outils": round(mean(len(r["outils"]) for r in results), 1),
    }


def candidates(args: argparse.Namespace) -> list[tuple[harness.Candidate, dict]]:
    """Chaque combinaison de `--model`, `--mcp` et `--prompt`, avec la meta de son run. Tout est
    verifie avant la premiere question (endpoints connus et leurs cles, serveur importable,
    outils connus, prompt lisible) : une faute de frappe n'arrete pas la grille au milieu de la
    nuit."""
    models = args.model or [settings.BENCH_MODEL]
    for target in [*models, settings.BENCH_JUDGE_MODEL]:
        harness.endpoint(target)
    only = args.tools.split(",") if args.tools else None
    subagents = not args.no_subagents
    servers = args.mcp or [harness.SERVER]
    offered = {s: [t["function"]["name"] for t in harness.tools(only, path=s)] for s in servers}
    prompts = {p: Path(p).read_text(encoding="utf-8") for p in args.prompt or [str(harness.PROMPT)]}
    found = []
    for model, server, prompt in product(models, servers, prompts):
        candidate = harness.Candidate(
            model, prompts[prompt], server, only, subagents, args.temperature
        )
        meta = {"modele": model, "juge": settings.BENCH_JUDGE_MODEL, "serveur": server,
                "prompt": prompt, "outils": offered[server], "sous_agents": subagents,
                "temperature": args.temperature, "essais": args.repeat,
                "questions": args.questions}  # fmt: skip
        found.append((candidate, meta))
    return found


def main() -> None:
    parser = argparse.ArgumentParser(prog="vivia-bench", description=__doc__)
    parser.add_argument(
        "--model",
        action="append",
        help="modele candidat, modele@endpoint (ex. qwen3:8b@local, endpoints dans "
        "[bench.endpoints] de vivia.toml), repetable (defaut : BENCH_MODEL)",
    )
    parser.add_argument(
        "--mcp",
        action="append",
        help=f"serveur MCP dont les outils sont offerts, chemin Python de l'objet "
        f"(ex. vivia_old.mcp.server), repetable (defaut : {harness.SERVER})",
    )
    parser.add_argument(
        "--prompt", action="append", help=f"prompt systeme, repetable (defaut : {harness.PROMPT})"
    )
    parser.add_argument("--tools", help="outils offerts, separes par des virgules (defaut : tous)")
    parser.add_argument(
        "--no-subagents", action="store_true", help="sans delegate_task (offert par defaut)"
    )
    parser.add_argument(
        "--questions", default="*", help="motif sur l'id des questions (ex. 'donnees/incident/*')"
    )
    parser.add_argument("--repeat", type=int, default=1, help="essais par question (defaut : 1)")
    parser.add_argument(
        "--temperature",
        type=float,
        default=0.0,
        help="du candidat (defaut : 0, essais presque identiques ; celle de la prod pour "
        "mesurer la stabilite)",
    )
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat : 1 au moins")

    asked = questions(args.questions)
    if not asked:
        raise SystemExit(f"aucune question {args.questions!r} dans {QUESTIONS}/ (voir README)")
    runs = candidates(args)
    print(f"> {len(runs)} run(s) x {len(asked)} questions x {args.repeat} essai(s) "
          f"= {len(runs) * len(asked) * args.repeat} reponses")  # fmt: skip

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    RUNS.mkdir(parents=True, exist_ok=True)
    done: list[tuple[str, dict]] = []
    for k, (candidate, meta) in enumerate(runs, 1):
        path = RUNS / f"{stamp}-{k}.json"
        print(f"\n> run {k}/{len(runs)} : modele {meta['modele']}, serveur {meta['serveur']}, "
              f"prompt {meta['prompt']}, sous-agents {'oui' if candidate.subagents else 'non'}, "
              f"temperature {candidate.temperature}")  # fmt: skip
        # Ecrit a chaque question : un timeout a la derniere ne doit pas emporter le run.
        results: list[dict] = []
        run = {"meta": meta, "resultats": results}
        for result in campaign(asked, candidate, args.repeat):
            results.append(result)
            run["meta"] = {"synthese": summary(results), **meta}
            path.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n{report(results)}\n\n{path}")
        done.append((str(path), run))
    if len(done) > 1:
        print(f"\n{compare.compare(done)}")


if __name__ == "__main__":
    main()
