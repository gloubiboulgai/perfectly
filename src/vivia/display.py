"""Resultat d'outil montre en entier a l'utilisateur, sans passer par le modele.

Un outil qui renvoie `Display` reste un outil texte (tests, bench). Servi par MCP (`vivia.mcp`),
son texte va au modele et son `meta` au `_meta` du resultat, que le client MCP d'Open WebUI ne
transmet qu'a l'app `URI` : la page `HTML` affiche dans le chat un tableau (`table`) ou un graphe
de tables (`lineage`), selon `meta["view"]`, sous un titre qui dit ce qui est montre : le SQL de
`run_select`, le depart, le sens et l'origine d'un lignage.

Le texte ne dit pas que l'utilisateur voit le resultat, le prompt systeme de l'agent principal
s'en charge : un sous-agent recoit le meme texte, et ses tableaux ne sont montres a personne."""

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


def table(text: str, title: str, columns: list[str], rows: list[tuple]) -> Display:
    """Tableau de `rows`, coupe a `ROWS` lignes et `CHARS` caracteres, sous `title`. Vide, il
    est montre aussi : ses colonnes et son titre disent ce qui n'a rien rendu."""
    kept: list[list[int | float | str | None]] = []
    size = 0
    for row in rows[:ROWS]:
        cells = [v if v is None or isinstance(v, int | float) else str(v) for v in row]
        size += len(repr(cells))
        if size > CHARS:
            break
        kept.append(cells)
    cut = len(kept) < len(rows) or len(rows) == ROWS
    meta = {"view": "table", "title": title, "columns": columns, "rows": kept, "cut": cut}
    return _shown(text, meta)


def lineage(
    text: str,
    title: str,
    nodes: list[dict[str, Any]],
    edges: list[tuple[str, str]],
    upstream: bool,
    detail: Display | None = None,
) -> Display:
    """Graphe de tables ou de colonnes sous `title`, coupe a `NODES` noeuds. `nodes` : {id,
    zone, level}, du plus proche au plus lointain, plus `table` pour une colonne (l'app regroupe
    les colonnes d'une table) et `view` pour une vue ou sa colonne (l'app peut masquer les vues
    en gardant leurs liens) ; `edges` : (source, cible) ; `upstream` : niveaux comptes vers
    les sources (l'app les place a gauche) ; `detail` : un tableau (`table`) que l'app montre
    sur demande a la place du graphe, et exporte en CSV."""
    kept = nodes[:NODES]
    ids = {n["id"] for n in kept}
    links = [[s, t] for s, t in edges if s in ids and t in ids]
    cut = len(kept) < len(nodes)
    meta = {"view": "lineage", "title": title, "nodes": kept, "edges": links,
            "upstream": upstream, "cut": cut}  # fmt: skip
    return _shown(text, {**meta, "detail": detail.meta if detail else None})


def _shown(text: str, meta: dict[str, Any]) -> Display:
    """`text` tel quel pour le modele, `meta` pour l'app."""
    shown = Display(text)
    shown.meta = meta
    return shown
