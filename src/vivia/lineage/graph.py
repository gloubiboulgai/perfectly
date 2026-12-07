"""Graphe colonne -> colonne de toutes les operations ELT et des vues, ecrit par
`vivia-lineage-build`. Parcouru vers l'amont par `trace_column`, vers l'aval par
`find_impacts`.

Un noeud `SCHEMA.TABLE.*` designe toute la table : cible d'un filtre (la colonne source choisit
les lignes), ou extremite d'un lien `table` (un `*` sur une table hors dictionnaire, colonnes
inconnues). Le parcours le developpe en toutes les colonnes de la table.

Le texte des outils separe les valeurs (chemins de liens `valeur` et `table`) des lignes
(liens `filtre` qui touchent ce chemin) : le LLM n'a pas a reconstituer pourquoi une colonne
est touchee."""

import csv
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from vivia.display import Display, table
from vivia.lineage import FILTER, TABLE, VALUE
from vivia.oracle.format import MAX_CHARS

GRAPH = Path("artifacts/lineage/edges.csv")
VIEW = "VUE"  # `chain` d'une arete issue du texte d'une vue (`flow` = SCHEMA.VUE)
DATA = frozenset({VALUE, TABLE})  # liens qui portent des valeurs
FILTERS = frozenset({FILTER})  # liens qui choisissent des lignes
ANY = DATA | FILTERS
EDGE_COLUMNS = ["niveau", "nature", "source", "cible", "chaine", "flux", "op"]
SHOWN = 30  # noms affiches au plus dans une liste
FILTERS_UP = (
    "Ces colonnes choisissent les lignes des tables du chemin (WHERE, jointure, GROUP BY) ; "
    "get_operation montre la condition."
)
ROWS_DOWN = (
    "La colonne filtre ou joint ces tables : elles peuvent gagner, perdre ou changer de lignes ; "
    "get_operation montre la condition."
)

type Index = dict[str, list["Edge"]]


class Edge(NamedTuple):
    source: str
    target: str
    chain: str
    flow: str
    operation_nr: int
    kind: str = VALUE

    def via(self) -> str:
        where = f"vue {self.flow}" if self.chain == VIEW else (
            f"flux {self.flow} op {self.operation_nr} (chaine {self.chain})"
        )  # fmt: skip
        return where + (" · niveau table : `*` non developpe" if self.kind == TABLE else "")


class Graph(NamedTuple):
    up: Index  # aretes par noeud cible
    down: Index  # aretes par noeud source
    tables: dict[str, set[str]]  # noeuds de chaque table


def load() -> Graph:
    """Le graphe, relu s'il change."""
    if not GRAPH.exists():
        raise ValueError("Graphe de lineage absent : lancer `vivia-lineage-build` (run complet).")
    return _read(GRAPH, GRAPH.stat().st_mtime)


@lru_cache(maxsize=1)
def _read(path: Path, mtime: float) -> Graph:
    up: Index = defaultdict(list)
    down: Index = defaultdict(list)
    tables: dict[str, set[str]] = defaultdict(set)
    with path.open(encoding="utf-8", newline="") as f:
        for row in list(csv.reader(f))[1:]:
            source, target, chain, flow, nr, *kind = row  # sans nature : graphe d'avant les filtres
            edge = Edge(source, target, chain, flow, int(nr), *kind)
            up[edge.target].append(edge)
            down[edge.source].append(edge)
            for node in (edge.source, edge.target):
                tables[_table(node)].add(node)
    return Graph(dict(up), dict(down), dict(tables))


def _table(node: str) -> str:
    return node.rsplit(".", 1)[0]


def resolve(column: str, graph: Graph) -> str:
    """`SCHEMA.TABLE.COLONNE` ou `TABLE.COLONNE` -> noeud du graphe, ou LookupError qui dit
    quoi essayer. Une colonne d'une table connue seulement au niveau table (`T.*`) est
    acceptee : son parcours passe par ce niveau."""
    name = column.strip().replace('"', "").upper()
    if name.count(".") not in (1, 2):
        raise ValueError(f"`{column}` : attendu TABLE.COLONNE ou SCHEMA.TABLE.COLONNE.")
    nodes = graph.up.keys() | graph.down.keys()
    found = [name] if name in nodes else [n for n in nodes if n.endswith("." + name)]
    table, col = name.rsplit(".", 1)
    if not found:  # pas de lien a la colonne, mais peut-etre a toute sa table
        found = [f"{t}.{col}" for t in graph.tables if t == table or t.endswith("." + table)]
        found = [n for n in found if f"{_table(n)}.*" in nodes]
    if len(found) == 1:
        return found[0]
    if found:
        raise LookupError(f"`{column}` ambigu, preciser le schema : {', '.join(sorted(found))}.")
    near = sorted(n for n in nodes if _table(n).endswith(table))[:15]
    if near:
        raise LookupError(
            f"`{column}` absente du graphe. Colonnes de la table : {', '.join(near)}."
        )
    raise LookupError(
        f"`{table}` absente du graphe : aucune operation ni vue ne la lit ni ne l'ecrit "
        "(verifier le nom avec search_objects)."
    )


def _next(node: str, index: Index, graph: Graph, kinds: frozenset[str]) -> list[Edge]:
    """Aretes de nature `kinds` qui partent de `node` : les siennes et celles de toute sa table
    (`T.*`) ; pour `T.*`, celles de chaque colonne de la table."""
    table = _table(node)
    if node.endswith(".*"):
        edges = [e for n in sorted(graph.tables.get(table, ())) for e in index.get(n, ())]
    else:
        edges = index.get(node, []) + index.get(f"{table}.*", [])
    return [e for e in edges if e.kind in kinds]


def _end(edge: Edge, upstream: bool) -> str:
    return edge.source if upstream else edge.target


def _index(graph: Graph, upstream: bool) -> Index:
    return graph.up if upstream else graph.down


def walk(
    starts: Iterable[str], graph: Graph, upstream: bool, kinds: frozenset[str] = DATA
) -> list[list[Edge]]:
    """Aretes par niveau a partir de `starts`, chaque noeud developpe une seule fois (les
    chargements incrementaux bouclent : T lit T)."""
    index = _index(graph, upstream)
    frontier = list(dict.fromkeys(starts))
    levels, seen = [], set(frontier)
    while frontier:
        level = list(dict.fromkeys(e for n in frontier for e in _next(n, index, graph, kinds)))
        frontier = [n for n in dict.fromkeys(_end(e, upstream) for e in level) if n not in seen]
        seen.update(frontier)
        if level:
            levels.append(level)
    return levels


def report(column: str, upstream: bool) -> Display:
    """Texte renvoye par trace_column (`upstream`) et find_impacts : d'abord les valeurs (liens
    par niveau, extremites), puis les lignes (filtres qui touchent ce chemin). La partie lignes,
    courte, est toujours affichee ; la partie valeurs est coupee si elle depasse. Tous les
    liens, sans coupe, vont au tableau montre a l'utilisateur."""
    graph = load()
    node = resolve(column, graph)
    levels = walk([node], graph, upstream)
    index = _index(graph, upstream)
    path = [node, *(_end(e, upstream) for level in levels for e in level)]
    filters = list(dict.fromkeys(e for n in path for e in _next(n, index, graph, FILTERS)))
    date = datetime.fromtimestamp(GRAPH.stat().st_mtime).strftime("%d/%m/%Y %H:%M")
    head = f"{'Sources' if upstream else 'Impacts'} de `{node}` (graphe du {date}) :"
    if not levels and not filters:
        nothing = "aucune source : constante, ou table chargee hors des operations ELT."
        return Display(f"{head} {nothing if upstream else 'aucune operation ni vue ne la lit.'}")
    rows = _rows(filters, graph, upstream)
    values = _values(levels, graph, upstream, MAX_CHARS - len("\n".join(rows)))
    edges = [(depth, *_edge(e)) for depth, level in enumerate(levels, 1) for e in level]
    edges += [(None, *_edge(e)) for e in filters]
    return table("\n".join([head, *values, *rows]), EDGE_COLUMNS, edges)


def _edge(e: Edge) -> tuple:
    return e.kind, e.source, e.target, e.chain, e.flow, e.operation_nr


def _values(levels: list[list[Edge]], graph: Graph, upstream: bool, budget: int) -> list[str]:
    title = "Origines des valeurs" if upstream else "Valeurs touchees"
    if not levels:
        return ["", f"{title} : aucune."]
    index = _index(graph, upstream)
    reached = {_end(e, upstream) for level in levels for e in level}
    ends = sorted(n for n in reached if not _next(n, index, graph, DATA))
    label = "Origines" if upstream else "Colonnes finales"
    lines = ["", f"## {title}", "", f"{label} : {_names(ends)}"]
    if any(e.kind == TABLE for level in levels for e in level):
        lines.append("`T.*` = toute la table T : un `SELECT *` sur une table hors dictionnaire, "
                     "on sait quelle table alimente l'autre, pas quelles colonnes.")  # fmt: skip
    arrow, total, shown = "<-" if upstream else "->", sum(map(len, levels)), 0
    for depth, level in enumerate(levels, 1):
        lines += ["", f"Niveau {depth}"]
        for e in level:
            a, b = (e.target, e.source) if upstream else (e.source, e.target)
            lines.append(f"- `{a}` {arrow} `{b}` — {e.via()}")
            shown += 1
            if sum(map(len, lines)) > budget:
                lines.append(f"\n… {total - shown} liens de plus : partir d'une colonne du "
                             "dernier niveau affiche.")  # fmt: skip
                return lines
    return lines


def _rows(filters: list[Edge], graph: Graph, upstream: bool) -> list[str]:
    """Vers l'aval : les tables filtrees par le chemin, puis tout ce qu'elles alimentent. Vers
    l'amont : les colonnes qui filtrent les tables du chemin."""
    if not filters:
        return []
    if upstream:
        found = [f"- `{e.source}` filtre `{_table(e.target)}` — {e.via()}" for e in filters]
        return ["", "## Filtres", "", FILTERS_UP, *_capped(found)]
    found = [f"- `{_table(e.target)}` filtree par `{e.source}` — {e.via()}" for e in filters]
    lines = ["", "## Lignes touchees", "", ROWS_DOWN, *_capped(found)]
    filtered = {_table(e.target) for e in filters}
    below = {_table(e.target) for level in walk({e.target for e in filters}, graph, False, ANY)
             for e in level} - filtered  # fmt: skip
    if below:
        lines += ["", f"Tables alimentees par ces tables ({len(below)}) : {_names(sorted(below))}"]
    return lines


def _capped(lines: list[str]) -> list[str]:
    return lines[:SHOWN] + ([f"- … {len(lines) - SHOWN} de plus"] if len(lines) > SHOWN else [])


def _names(names: list[str]) -> str:
    return ", ".join(f"`{n}`" for n in names[:SHOWN]) + (" …" if len(names) > SHOWN else "")
