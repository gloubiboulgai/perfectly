"""Rejoue dans Phoenix les votes 👍/👎 deja presents dans Open WebUI (0.10+). Idempotent.

La fonction `phoenix_feedback` ne voit que les votes donnes pendant qu'elle est active.
Ici on relit tous les feedbacks via l'API admin et on les poste avec la meme traduction
(`annotation`) : l'`identifier` est l'id du feedback, donc relancer met a jour au lieu
d'empiler. Seuls les tours deja traces par `phoenix_tracing` ont un span a annoter.
"""

import argparse
import importlib.util
from collections import Counter
from pathlib import Path
from types import ModuleType

from vivia.configure.client import OpenWebUI, load_config

FUNCTION = Path("src/openwebui/functions/phoenix_feedback.py")


def load_function() -> ModuleType:
    """Importe la fonction Open WebUI par son chemin (elle vit hors du package)."""
    spec = importlib.util.spec_from_file_location("phoenix_feedback", FUNCTION)
    if spec is None or spec.loader is None:
        raise ImportError(f"fonction Open WebUI illisible : {FUNCTION}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def backfill(items: list[dict], project: str, endpoint: str, dry_run: bool = False) -> Counter:
    fn = load_function()
    stats: Counter = Counter()
    for feedback in items:
        item = fn.annotation(feedback, project)
        if not item:
            stats["ignore"] += 1  # arene, brouillon sans vote, ids manquants
        elif dry_run:
            stats["a_envoyer"] += 1
        else:
            status = fn.post(endpoint, item)
            if 200 <= status < 300:
                stats["annote"] += 1
            elif status == 404:
                stats["sans_span"] += 1  # tour non trace par phoenix_tracing
            else:
                stats["erreur"] += 1
                print(f"  ! feedback {item['identifier']} -> HTTP {status}")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--dry-run", action="store_true", help="compte sans rien envoyer")
    args = parser.parse_args()

    cfg = load_config()
    declared = next(f for f in cfg["functions"] if f["id"] == "phoenix_feedback")
    project, endpoint = declared["valves"]["project_name"], cfg["phoenix"]["url"]
    items = OpenWebUI(cfg["openwebui"]["url"], cfg["admin"]).call(
        "GET", "/api/v1/evaluations/feedbacks/all/export"
    )
    print(f"> {len(items)} feedbacks, projet Phoenix '{project}', {endpoint}")
    stats = backfill(items, project, endpoint, args.dry_run)
    print(", ".join(f"{k}={v}" for k, v in sorted(stats.items())) or "rien a faire")


if __name__ == "__main__":
    main()
