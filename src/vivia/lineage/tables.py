"""Lignage au niveau table, commun a get_dependencies (declare : V_M_TRAC_DATA) et a
get_code_dependencies (le lignage colonne du code, ramene aux tables) : niveaux depuis une
table, texte coupe au budget du modele, graphe complet pour l'utilisateur. Le titre nomme
l'origine du lignage : les deux outils se comparent sur la meme forme."""

from collections import defaultdict

from vivia.display import Display, lineage
from vivia.oracle.format import MAX_CHARS, markdown_table

SHOWN = 30  # noms au plus par ligne du texte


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
    table: str,
    links: list[tuple[str, str, str, str]],
    zones: dict[str, str],
    upstream: bool,
    origin: str,
    zoom: str | None = None,
) -> Display:
    """Tables par niveau, les extremites d'abord ; tout le lignage va au graphe montre a
    l'utilisateur. `links` : (source, cible, chaine, flux qui fait le lien, montre au survol) ;
    `origin` : d'ou vient le lignage, dans le titre (« V_M_TRAC_DATA », « le code »).

    Trop long pour le budget du modele et sur plusieurs chaines, le texte est un resume par
    chaine ; `zoom` (une chaine) ne garde que les liens qu'elle charge, texte et graphe. Les
    niveaux restent ceux du lignage entier : la distance a `table` ne change pas."""
    ops: dict[tuple[str, str], list[str]] = defaultdict(list)
    chains: dict[tuple[str, str], set[str]] = defaultdict(set)
    for source, target, chain, op in links:
        ops[source, target].append(op)
        chains[source, target].add(chain)
    levels = walk(table, list(ops), upstream)
    if len(levels) == 1:
        empty = "Aucune source" if upstream else "Aucune table alimentee"
        return Display(f"{empty} pour {table} selon {origin}.")
    kept = sorted((s, t) for s, t in ops if s in levels and t in levels)
    zoom = (zoom or "").strip().upper()
    if zoom:
        found = sorted({c for p in kept for c in chains[p]})
        kept = [p for p in kept if zoom in chains[p]]
        if not kept:
            raise LookupError(f"zoom `{zoom}` absent de ce lignage. Chaines : {', '.join(found)}.")
        drawn = {n for p in kept for n in p}  # le graphe garde les deux bouts de chaque lien
        far = {s if upstream else t for s, t in kept}  # le texte : ce que la chaine lit ou charge
        graphed = {n: lv for n, lv in levels.items() if n == table or n in drawn}
        levels = {n: lv for n, lv in levels.items() if n == table or n in far}
    else:
        graphed = levels
    # Une origine n'a pas de source (une table finale, pas de cible) ; T lit T ne compte pas.
    continued = {t if upstream else s for s, t in kept if s != t}
    ends = sorted(n for n in levels if n != table and n not in continued)

    depth = max(levels.values())
    kind = "Sources de" if upstream else "Tables alimentees par"
    title = f"{kind} {table} selon {origin}" + (f", zoom {zoom}" if zoom else "")
    lines = [
        f"## {title} : {len(levels) - 1} tables sur {depth} niveau(x), "
        + (
            f"tables {'lues' if upstream else 'chargees'} par {zoom}" if zoom else "lignage complet"
        ),
        "",
        f"{'Origines' if upstream else 'Tables finales'} ({len(ends)}) : "
        + (_names(ends, zones) or "aucune"),
        "",
    ]
    rows = [(d, sorted(n for n, lv in levels.items() if lv == d)) for d in range(1, depth + 1)]
    detail = [f"- Niveau {d} ({len(found)}) : {_names(found, zones)}" for d, found in rows if found]
    by_chain = _by_chain(kept, chains, levels, upstream)
    if sum(map(len, lines + detail)) > MAX_CHARS and not zoom and len(by_chain) > 1:
        lines += ["Trop de tables pour les detailler : resume par chaine.", "",
                  markdown_table(["zoom", "niveau", "tables"], by_chain, SHOWN), "",
                  "niveau : la table de la chaine la plus proche de la table de depart. "
                  'Detailler : le meme appel avec zoom="<chaine>".']  # fmt: skip
    else:
        for line in detail:
            if sum(map(len, lines)) + len(line) > MAX_CHARS:
                lines.append("- Niveaux suivants : non detailles ici, voir le graphe.")
                break
            lines.append(line)

    order = sorted(graphed, key=lambda n: (graphed[n], n))
    nodes = [{"id": n, "zone": zones.get(n), "level": graphed[n]} for n in order]
    edges = [(s, t, "\n".join(sorted(set(ops[s, t])))) for s, t in kept]
    return lineage("\n".join(lines), title, nodes, edges, upstream)


def _by_chain(
    kept: list[tuple[str, str]],
    chains: dict[tuple[str, str], set[str]],
    levels: dict[str, int],
    upstream: bool,
) -> list[tuple[str, int, int]]:
    """(chaine, niveau le plus proche, tables) : les tables qu'une chaine charge (vers l'aval)
    ou dont elle charge le chemin (vers l'amont), la plus proche de la table de depart d'abord."""
    reached: dict[str, set[str]] = defaultdict(set)
    for s, t in kept:
        for chain in chains[s, t]:
            reached[chain].add(s if upstream else t)
    rows = [(c, min(levels[n] for n in found), len(found)) for c, found in reached.items()]
    return sorted(rows, key=lambda r: (r[1], r[0]))
