"""Une campagne : les questions du dataset, posees a chaque candidat, puis notees.

La campagne est un fichier TOML (`benchmark_campaigns/`, cles de `Campaign`), seule
configuration du bench : versionnee, elle se rejoue telle quelle. Un candidat nomme ce qu'il
mesure -- le modele et son endpoint (`qwen3:8b@local`), le prompt systeme, le serveur MCP et ses
outils, les skills, les sous-agents, la temperature. Le juge garde son endpoint quel que soit
celui du candidat. Chaque combinaison de `models`, `servers`, `prompts` et `skills` est un run,
ecrit dans artifacts/bench/runs/ sous un nom qui dit sa campagne et ce qui le distingue des
autres runs, puis les runs sont compares (`vivia.bench.compare`). Comparer
n'a de sens que sur le meme dataset : c'est pour cela que `benchmark_questions/` est commite.
Le deroulement de la campagne, appel par appel, est dans son journal (`vivia.bench.journal`).
"""

import argparse
import json
import logging
import re
import time
import tomllib
from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from fnmatch import fnmatchcase
from itertools import product
from pathlib import Path
from statistics import mean

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vivia import llm
from vivia.bench import compare, harness, journal, judge

QUESTIONS = Path("benchmark_questions")
TYPES = ("comprehension", "donnees", "decision")  # le premier dossier : comment la noter
# `## Référence`, puis `## Notes` (facultatif)
SECTION = re.compile(r"^## +(.+?)\s*$", re.M)  # NOSONAR
SQL = re.compile(r"```sql\s*\n([^`]*?)\s*```")  # references d'une question de donnees  # NOSONAR
RUNS = Path("artifacts/bench/runs")
LOGS = Path("artifacts/bench/logs")  # hors de RUNS : `runs/<horodatage>-*.json` reste des runs
MESURES = ("exactitude", "honnetete", "latence_s")
# Une question de donnees est aussi notee sur ses lignes et ses colonnes, une question de
# decision sur les chaines retrouvees et proposees.
MESURES_TYPE = {"donnees": ("lignes", "colonnes", "concision"), "decision": ("rappel", "precision")}
GRILLE = ("modele", "serveur", "prompt", "skills")  # les axes croises, qui nomment les runs

log = logging.getLogger(__name__)


class Campaign(BaseModel):
    """Ce que mesure une campagne ; une cle absente du fichier prend la valeur ci-dessous, une
    cle inconnue arrete tout. `models`, `servers`, `prompts` et `skills` se croisent : un run par
    combinaison."""

    model_config = ConfigDict(extra="forbid")

    # Candidats, modele@endpoint, puis le juge, plus fort qu'eux.
    models: list[str] = Field(default=["qwen3:8b@local"], min_length=1)
    judge: str = "qwen3.6:35b@local"
    # Serveurs MCP (chemin Python de l'objet) et prompts systeme (fichiers).
    servers: list[str] = Field(default=[harness.SERVER], min_length=1)
    prompts: list[str] = Field(default=[str(harness.PROMPT)], min_length=1)
    # Jeux de skills, chacun une liste de dossiers (defaut : celui de vivia.toml) ; [] : aucun.
    skills: list[list[str]] = Field(
        default_factory=lambda: [list(harness.declared())], min_length=1
    )
    tools: list[str] | None = None  # outils offerts (defaut : tous ceux du serveur)
    subagents: bool = True  # `delegate_task` offert, comme en prod
    questions: str = "*"  # motif sur l'id des questions (ex. 'donnees/incident/*')
    repeat: int = Field(default=1, ge=1)  # essais par question
    temperature: float = 0.0  # du candidat ; celle de la prod mesure la stabilite
    # Secondes par reponse, pour le candidat (sous-agents compris), puis pour le juge : depasse,
    # la question echoue (`arret = "duree"`), pas la campagne.
    max_seconds: int = Field(default=1800, gt=0)


def load(path: Path) -> Campaign:
    """La campagne du fichier `path`. Une cle inconnue, une valeur du mauvais type ou un TOML
    invalide arrete tout, avant la premiere question."""
    try:
        return Campaign.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as err:
        raise SystemExit(f"{path} : {err}") from None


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
    juge ne les lisent). `comprehension` : une reponse, que le juge compare ; `donnees` : un ou
    plusieurs blocs `sql`, la liste des requetes, notees par execution (plusieurs : la reponse
    doit les couvrir toutes) ; `decision` : une ligne par decision (`- recharger : CHAINE,
    CHAINE`), les chaines par decision (`judge.decisions`). Une question mal formee arrete la
    campagne."""
    kind, _, slug = id_.partition("/")
    if kind not in TYPES or not slug:
        raise SystemExit(
            f"{path} : a ranger dans {QUESTIONS}/comprehension/, donnees/ ou decision/"
        )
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
        if not (queries := SQL.findall(reference)) or SQL.sub("", reference).strip():
            raise SystemExit(f"{path} : la reference d'une question de donnees est un ou "
                             "plusieurs blocs ```sql, sans texte autour")  # fmt: skip
        reference = queries
    if kind == "decision":
        try:
            reference = judge.decisions(bodies[0], strict=True)
        except ValueError as err:
            raise SystemExit(f"{path} : {err} ; la reference d'une question de decision est "
                             "une ligne par decision, `- recharger : A, B`") from None  # fmt: skip
    return {"id": id_, "type": kind, "question": question.strip(), "reference": reference}


def campaign(
    asked: list[dict],
    candidate: harness.Candidate,
    judge_model: str,
    repeat: int = 1,
    max_seconds: float | None = None,
) -> Iterator[dict]:
    """Chaque question, `repeat` fois : une reponse du candidat, puis sa note par `judge_model`,
    rendue des qu'elle est notee. Tout le dataset par essai : un run interrompu a deja vu chaque
    question. Le candidat, puis le juge, ont chacun `max_seconds` (sans limite : None). Chaque
    ligne du journal porte la question, l'essai et le role (candidat, juge) ; une erreur y est
    ecrite avec sa trace, puis arrete la campagne."""

    def deadline() -> float | None:
        return None if max_seconds is None else time.monotonic() + max_seconds

    total = len(asked) * repeat
    for index, (essai, question) in enumerate(product(range(1, repeat + 1), asked), 1):
        with journal.context(question=question["id"], essai=essai):
            log.info("[%d/%d] %s, essai %d", index, total, question["id"], essai)
            try:
                with journal.context(role="candidat"):
                    answer = harness.ask(question["question"], candidate, deadline=deadline())
                with journal.context(role="juge"):
                    scores = judge.score(answer, question, judge_model, deadline())
            except Exception:
                log.exception("campagne arretee : %s, essai %d", question["id"], essai)
                raise
            log.info("[%d/%d] %s exactitude=%.0f honnetete=%.0f %ss%s", index, total,
                     question["id"], scores["exactitude"], scores["honnetete"],
                     scores["latence_s"], f" arret={answer['arret']}" if answer["arret"] else "",
                     extra={**scores, "arret": answer["arret"]})  # fmt: skip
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
        mesures = MESURES + MESURES_TYPE.get(kind, ())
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


def candidates(config: Campaign, path: Path) -> list[tuple[harness.Candidate, dict]]:
    """Chaque combinaison de `models`, `servers`, `prompts` et `skills`, avec la meta de son run,
    qui garde toute la campagne (`path` et ses valeurs, defauts compris) : le run dit comment il
    a ete produit, meme si le fichier change ensuite. Tout est verifie avant la premiere question
    (endpoints connus, serveurs importables, outils connus, prompts et skills lisibles) : une
    faute de frappe n'arrete pas la grille au milieu de la nuit."""
    for target in [*config.models, config.judge]:
        llm.target(target)
    servers = config.servers
    offered = {s: [t["function"]["name"] for t in harness.tools(config.tools, path=s)]
               for s in servers}  # fmt: skip
    prompts = {p: Path(p).read_text(encoding="utf-8") for p in config.prompts}
    skills = {tuple(s): list(harness.skill_tools(tuple(s))) for s in config.skills}
    found = []
    for model, server, prompt, folders in product(config.models, servers, prompts, skills):
        candidate = harness.Candidate(model, prompts[prompt], server, config.tools,
                                      config.subagents, config.temperature, folders)  # fmt: skip
        meta = {"modele": model, "juge": config.judge, "serveur": server, "prompt": prompt,
                "skills": list(folders), "outils": offered[server] + skills[folders],
                "sous_agents": config.subagents, "temperature": config.temperature,
                "essais": config.repeat, "questions": config.questions,
                "campagne": {"fichier": str(path), **config.model_dump()}}  # fmt: skip
        found.append((candidate, meta))
    return found


def names(path: Path, metas: list[dict]) -> list[str]:
    """Le nom de chaque run, sans son horodatage : la campagne (le nom de son fichier), puis,
    dans une grille, son numero et la valeur de chaque axe qui change d'un run a l'autre
    (`local-vs-cluster-2-qwen3.6-35b@cluster`). Un prompt s'y nomme par son fichier, sans
    dossier ; un caractere interdit dans un nom de fichier Windows (`:`, `/`) devient `-`."""
    if len(metas) == 1:
        return [path.stem]

    def value(meta: dict, axe: str) -> str:
        found = Path(meta[axe]).stem if axe == "prompt" else compare.axis(meta, axe)
        return re.sub(r"[^\w.@+-]+", "-", found)

    varying = [a for a in GRILLE if len({value(m, a) for m in metas}) > 1]
    return ["-".join([path.stem, str(k), *(value(m, a) for a in varying)])
            for k, m in enumerate(metas, 1)]  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(prog="vivia-bench", description=__doc__)
    parser.add_argument(
        "campaign", type=Path, help="la campagne, un TOML (ex. benchmark_campaigns/default.toml)"
    )
    path = parser.parse_args().campaign
    config = load(path)

    asked = questions(config.questions)
    if not asked:
        raise SystemExit(f"aucune question {config.questions!r} dans {QUESTIONS}/ (voir README)")
    runs = candidates(config, path)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    journal.start(logs := LOGS / f"{stamp}-{path.stem}.log.json")
    log.info("%s : %d run(s) x %d questions x %d essai(s) = %d reponses, journal %s", path,
             len(runs), len(asked), config.repeat, len(runs) * len(asked) * config.repeat,
             logs)  # fmt: skip
    RUNS.mkdir(parents=True, exist_ok=True)
    done: list[tuple[str, dict]] = []
    labels = names(path, [meta for _, meta in runs])
    for k, ((candidate, meta), label) in enumerate(zip(runs, labels, strict=True), 1):
        out = RUNS / f"{stamp}-{label}.json"
        log.info("run %d/%d (%s) : modele %s, serveur %s, prompt %s, skills %s, sous-agents %s, "
                 "temperature %s", k, len(runs), label, meta["modele"], meta["serveur"],
                 meta["prompt"], compare.axis(meta, "skills"),
                 "oui" if candidate.subagents else "non", candidate.temperature)  # fmt: skip
        # Ecrit a chaque question : un timeout a la derniere ne doit pas emporter le run.
        results: list[dict] = []
        run = {"meta": meta, "resultats": results}
        with journal.context(run=k):
            for result in campaign(
                asked, candidate, config.judge, config.repeat, config.max_seconds
            ):
                results.append(result)
                run["meta"] = {"synthese": summary(results), **meta}
                out.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n{report(results)}\n\n{out}")
        done.append((str(out), run))
    if len(done) > 1:
        print(f"\n{compare.compare(done)}")
    print(f"\njournal : {logs}")


if __name__ == "__main__":
    main()
