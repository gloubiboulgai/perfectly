"""Resultat d'outil montre en entier a l'utilisateur, sans passer par le modele.

Un outil qui renvoie `Display` reste un outil texte (tests, bench). Servi par MCP (`vivia.mcp`),
son texte va au modele et son `meta` au `_meta` du resultat, que le client MCP d'Open WebUI ne
transmet qu'a l'app `URI` : la page `HTML` affiche dans le chat un tableau (`table`) ou un graphe
de tables (`lineage`), selon `meta["view"]`."""

from pathlib import Path
from typing import Any

URI = "ui://vivia/display"
HTML = Path("src/vivia/display.html")
ROWS = 1000  # lignes au plus envoyees au tableau
NODES = 1500  # tables au plus envoyees au graphe : au-dela, il n'est plus lisible
# shortcut: budget grossier (taille du repr des lignes) ; le resultat est stocke dans le JSON
# du chat, a revoir si on veut afficher plus gros.
CHARS = 1_000_000


class Display(str):
    """Texte pour le modele ; `meta` porte ce que l'app affiche (None : le texte seul)."""

    meta: dict[str, Any] | None = None


def table(text: str, columns: list[str], rows: list[tuple]) -> Display:
    """Tableau de `rows`, coupe a `ROWS` lignes et `CHARS` caracteres."""
    if not rows:
        return Display(text)
    kept: list[list[int | float | str | None]] = []
    size = 0
    for row in rows[:ROWS]:
        cells = [v if v is None or isinstance(v, int | float) else str(v) for v in row]
        size += len(repr(cells))
        if size > CHARS:
            break
        kept.append(cells)
    cut = len(kept) < len(rows) or len(rows) == ROWS
    seen = f"les {len(kept)} premieres lignes" if cut else "toutes les lignes"
    meta = {"view": "table", "columns": columns, "rows": kept, "cut": cut}
    return _shown(text, f"{seen} dans un tableau (tri, filtre, export CSV)", meta)


def lineage(
    text: str, nodes: list[dict[str, Any]], edges: list[tuple[str, str]], upstream: bool
) -> Display:
    """Graphe de tables, coupe a `NODES` tables. `nodes` : {id, zone, level}, du plus proche au
    plus lointain ; `edges` : (source, cible) ; `upstream` : niveaux comptes vers les sources
    (l'app les place a gauche)."""
    kept = nodes[:NODES]
    ids = {n["id"] for n in kept}
    cut = len(kept) < len(nodes)
    seen = f"les {len(kept)} tables les plus proches" if cut else "tout le lignage"
    links = [[s, t] for s, t in edges if s in ids and t in ids]
    meta = {"view": "lineage", "nodes": kept, "edges": links, "upstream": upstream, "cut": cut}
    return _shown(text, f"{seen} dans un graphe", meta)


def _shown(text: str, seen: str, meta: dict[str, Any]) -> Display:
    """`text` suivi d'une note : l'utilisateur voit deja `seen`, le modele n'a pas a recopier."""
    shown = Display(
        f"{text}\n\nL'utilisateur voit {seen}, affiche sous cet appel : ne pas le recopier, "
        "le commenter."
    )
    shown.meta = meta
    return shown
