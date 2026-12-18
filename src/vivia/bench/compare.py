"""Comparer des campagnes du bench : une ligne par run, puis les questions dont le verdict change.

    uv run vivia-bench-compare artifacts/bench/runs/20261208-230000-*.json

Les runs se comparent sur leurs questions communes : un dataset qui a change, ou un run
interrompu, ne fausse pas les moyennes. Un run nomme les axes qui le distinguent des autres
(modele, serveur MCP, prompt...).
"""

import argparse
import json
from pathlib import Path
from statistics import mean

MESURES = ("exactitude", "honnetete", "latence_s")
AXES = ("modele", "juge", "serveur", "prompt", "skills", "outils", "sous_agents", "temperature",
        "essais")  # fmt: skip


def by_question(run: dict) -> dict[str, list[dict]]:
    """Les resultats d'un run par question : un par essai."""
    found: dict[str, list[dict]] = {}
    for result in run["resultats"]:
        found.setdefault(result["id"], []).append(result)
    return found


def axis(meta: dict, name: str) -> str:
    """La valeur d'un axe : les skills par leurs dossiers (`oracle-elt+analyse-impact`, `aucun`),
    les outils offerts par leur nombre. Un run ecrit avant que l'axe existe donne `?`."""
    value = meta.get(name, "?")
    if name == "skills" and isinstance(value, list):
        return "+".join(Path(folder).name for folder in value) or "aucun"
    return str(len(value)) if isinstance(value, list) else str(value)


def successes(results: list[dict]) -> tuple[float, str]:
    """Part des essais exacts, et son texte (`2/3`)."""
    ok = sum(r["exactitude"] == 1 for r in results)
    return ok / len(results), f"{ok}/{len(results)}"


def compare(runs: list[tuple[str, dict]]) -> str:
    """Les runs (`(nom, run)`) : leurs moyennes, puis chaque question dont la part d'essais
    exacts differe d'un run a l'autre, les plus grands ecarts d'abord."""
    questions = [by_question(run) for _, run in runs]
    common = sorted(set.intersection(*(set(q) for q in questions)))
    if not common:
        return "aucune question commune a ces runs"
    varying = [a for a in AXES if len({axis(run["meta"], a) for _, run in runs}) > 1]
    lines = []
    for k, (name, run) in enumerate(runs, 1):
        label = " · ".join(f"{a} {axis(run['meta'], a)}" for a in varying)
        lines.append(f"  {k}  {name}" + (f"  ({label})" if label else ""))
    if any(len(q) > len(common) for q in questions):
        lines.append(f"  compares sur leurs {len(common)} questions communes")

    lines += ["", f"  {'run':>3} " + "".join(f"{m:>12}" for m in MESURES) + f"{'arrets':>8}"]
    for k, by_id in enumerate(questions, 1):
        done = [r for q in common for r in by_id[q]]
        means = "".join(f"{mean(r[m] for r in done):>12.2f}" for m in MESURES)
        lines.append(f"  {k:>3} {means}{sum(bool(r.get('arret')) for r in done):>8}")

    rows = []
    for q in common:
        rates = [successes(by_id[q]) for by_id in questions]
        shares = [share for share, _ in rates]
        if len(set(shares)) > 1:
            rows.append((min(shares) - max(shares), q, [text for _, text in rates]))
    if not rows:
        return "\n".join([*lines, "", "  meme verdict d'exactitude sur chaque question"])
    width = max(len(q) for _, q, _ in rows)
    lines += ["", "  exactitude des questions qui different (essais exacts / essais)"]
    lines.append(f"  {'':{width}}" + "".join(f"{k:>6}" for k in range(1, len(runs) + 1)))
    lines += [f"  {q:{width}}" + "".join(f"{t:>6}" for t in texts) for _, q, texts in sorted(rows)]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(prog="vivia-bench-compare", description=__doc__)
    parser.add_argument("runs", nargs="+", type=Path, help="fichiers de artifacts/bench/runs/")
    args = parser.parse_args()
    if len(args.runs) < 2:
        parser.error("deux runs au moins")
    if missing := [str(p) for p in args.runs if not p.is_file()]:
        parser.error(f"introuvable : {', '.join(missing)}")
    print(compare([(str(p), json.loads(p.read_text(encoding="utf-8"))) for p in args.runs]))


if __name__ == "__main__":
    main()
