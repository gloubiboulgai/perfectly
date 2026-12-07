from collections import defaultdict
from typing import Annotated, Literal

from pydantic import Field

from vivia.display import Display, lineage
from vivia.oracle import client, framework
from vivia.oracle.format import MAX_CHARS
from vivia.tools import tool

# --- queries ---

# Liens en cours de validite (le flux porte le nom de sa table). Tout le lignage declare est lu
# d'un coup puis parcouru en memoire : un seul aller-retour, cycles compris.
# shortcut: tout V_M_TRAC_DATA en memoire a chaque appel ; passer a un parcours par niveau en
# SQL si la vue depasse MAX_EDGES liens.
EDGES = (
    "SELECT DISTINCT source_application_code, source_name, target_name FROM ({source}) "
    "WHERE validity_end_date > SYSDATE"
)
COLUMNS = "source_application_code, source_name, target_name, validity_end_date"
MAX_EDGES = 200_000
SHOWN = 30  # noms au plus par ligne du texte

# --- format ---


def _walk(table: str, edges: list[tuple], upstream: bool) -> dict[str, int]:
    """Niveau de chaque table atteinte depuis `table` (0), au plus court : une table deja vue
    n'est jamais reprise, ce qui coupe les cycles (T lit T, A lit B lit A)."""
    nexts: dict[str, set[str]] = defaultdict(set)
    for _, source, target in edges:
        nexts[target if upstream else source].add(source if upstream else target)
    levels, frontier, depth = {table: 0}, [table], 0
    while frontier:
        depth += 1
        frontier = sorted({n for f in frontier for n in nexts[f] if n not in levels})
        levels.update(dict.fromkeys(frontier, depth))
    return levels


def _names(names: list[str], zones: dict[str, str]) -> str:
    text = ", ".join(f"`{n}` ({zones.get(n, '?')})" for n in names[:SHOWN])
    return text + (f" … et {len(names) - SHOWN} de plus" if len(names) > SHOWN else "")


def _report(table: str, edges: list[tuple], upstream: bool) -> Display:
    """Tables par niveau, les extremites d'abord, coupees au budget du modele ; tout le lignage
    va au graphe montre a l'utilisateur."""
    levels = _walk(table, edges, upstream)
    if len(levels) == 1:
        empty = "Aucune source declaree" if upstream else "Aucune table alimentee declaree"
        return Display(f"{empty} dans V_M_TRAC_DATA pour {table}.")
    zones = {source: zone for zone, source, _ in edges}
    links = sorted({(s, t) for _, s, t in edges if s in levels and t in levels})
    # Une origine n'a pas de source (une table finale, pas de cible) ; T lit T ne compte pas.
    continued = {t if upstream else s for s, t in links if s != t}
    ends = sorted(n for n in levels if n != table and n not in continued)

    depth = max(levels.values())
    title = f"Sources de {table}" if upstream else f"Tables alimentees par {table}"
    lines = [
        f"## {title} : {len(levels) - 1} tables sur {depth} niveau(x), lignage complet",
        "",
        f"{'Origines' if upstream else 'Tables finales'} ({len(ends)}) : "
        + (_names(ends, zones) or "aucune"),
        "",
    ]
    for d in range(1, depth + 1):
        found = sorted(n for n, lv in levels.items() if lv == d)
        line = f"- Niveau {d} ({len(found)}) : {_names(found, zones)}"
        if sum(map(len, lines)) + len(line) > MAX_CHARS:
            lines.append(f"- Niveaux {d} a {depth} : non detailles ici, voir le graphe.")
            break
        lines.append(line)
    if len(edges) == MAX_EDGES:
        lines += ["", f"V_M_TRAC_DATA lu jusqu'a {MAX_EDGES} liens : lignage peut-etre incomplet."]

    order = sorted(levels, key=lambda n: (levels[n], n))
    nodes = [{"id": n, "zone": zones.get(n), "level": levels[n]} for n in order]
    return lineage("\n".join(lines), nodes, links, upstream)


# --- tool ---


@tool
def get_dependencies(
    table: Annotated[str, Field(description="Table name without schema (e.g. 'P_FLUX').")],
    direction: Annotated[
        Literal["up", "down"],
        Field(description="'up': every table it is loaded from; 'down': every table it feeds."),
    ] = "up",
) -> Display:
    """List the whole table-level lineage of `table` declared in V_M_TRAC_DATA, level by level.

    'up' follows its sources up to the origins, 'down' the tables it feeds down to the last
    ones. The user sees the full graph; long levels are cut in the text.

    Example: get_dependencies("F_OPERATION", direction="down")
    """
    sql = EDGES.format(source=framework.select(framework.TRAC_DATA, COLUMNS))
    edges = client.fetch(sql, max_rows=MAX_EDGES)[1]
    return _report(table.strip().upper(), edges, upstream=direction == "up")
