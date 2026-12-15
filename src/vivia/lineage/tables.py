"""Lignage au niveau table, commun a get_dependencies (declare : V_M_TRAC_DATA) et a
get_code_dependencies (le lignage colonne du code, ramene aux tables) : niveaux depuis une
table, texte coupe au budget du modele, graphe complet pour l'utilisateur et ses liens en
tableau a cote. Le titre nomme l'origine du lignage : les deux outils se comparent sur la meme
forme."""

from collections import defaultdict

from vivia import display
from vivia.display import Display, lineage
from vivia.oracle.format import MAX_CHARS

SHOWN = 30  # noms au plus par ligne du texte
LINK_COLUMNS = ["niveau", "source", "zone source", "cible", "zone cible"]


def walk(table: str, links: list[tuple[str, str]], upstream: bool) -> dict[str, int]:
    """Niveau de chaque table atteinte depuis `table` (0), au plus court : une table deja vue
    n'est jamais reprise, ce qui coupe les cycles (T lit T, A lit B lit A)."""
    nexts: dict[str, set[str]] = defaultdict(set)
    for source, target in links:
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


def report(
    table: str, links: list[tuple[str, str]], zones: dict[str, str], upstream: bool, origin: str
) -> Display:
    """Tables par niveau, les extremites d'abord, coupees au budget du modele ; tout le lignage
    va au graphe montre a l'utilisateur, et au tableau de ses liens (niveau d'un lien : celui de
    sa table la plus lointaine). `links` : (source, cible) ; `origin` : d'ou vient le lignage,
    dans le titre (« V_M_TRAC_DATA », « le code »)."""
    levels = walk(table, links, upstream)
    if len(levels) == 1:
        empty = "Aucune source" if upstream else "Aucune table alimentee"
        return Display(f"{empty} pour {table} selon {origin}.")
    kept = sorted({(s, t) for s, t in links if s in levels and t in levels})
    # Une origine n'a pas de source (une table finale, pas de cible) ; T lit T ne compte pas.
    continued = {t if upstream else s for s, t in kept if s != t}
    ends = sorted(n for n in levels if n != table and n not in continued)

    depth = max(levels.values())
    kind = "Sources de" if upstream else "Tables alimentees par"
    title = f"{kind} {table} selon {origin}"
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

    order = sorted(levels, key=lambda n: (levels[n], n))
    nodes = [{"id": n, "zone": zones.get(n), "level": levels[n]} for n in order]
    rows = [(max(levels[s], levels[t]), s, zones.get(s), t, zones.get(t)) for s, t in kept]
    text = "\n".join(lines)
    detail = display.table(text, title, LINK_COLUMNS, sorted(rows, key=lambda row: row[0]))
    return lineage(text, title, nodes, kept, upstream, detail)
