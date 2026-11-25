"""Graphe colonne -> colonne de toutes les operations ELT et des vues, ecrit par
`vivia-lineage-coverage`. Parcouru vers l'amont par `trace_column`, vers l'aval par
`find_impacts`.

Un noeud `SCHEMA.TABLE.*` designe toute la table : cible d'un filtre (la colonne source choisit
les lignes), ou extremite d'un lien `table` (un `*` sur une table hors dictionnaire, colonnes
inconnues). Le parcours le developpe en toutes les colonnes de la table."""

import csv
from collections import defaultdict
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from vivia.lineage import FILTER, TABLE, VALUE
from vivia.oracle.format import MAX_CHARS

GRAPH = Path("artifacts/lineage/edges.csv")
VIEW = "VUE"  # `chain` d'une arete issue du texte d'une vue (`flow` = SCHEMA.VUE)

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
        return where + KIND_LABELS.get(self.kind, "")


KIND_LABELS = {
    FILTER: " · filtre : choisit les lignes de la table",
    TABLE: " · niveau table : `*` non developpe, colonnes inconnues",
}


class Graph(NamedTuple):
    up: Index  # aretes par noeud cible
    down: Index  # aretes par noeud source
    tables: dict[str, set[str]]  # noeuds de chaque table


def load() -> Graph:
    """Le graphe, relu s'il change."""
    if not GRAPH.exists():
        raise ValueError(
            "Graphe de lineage absent : lancer `vivia-lineage-coverage` (run complet)."
        )
    return _read(GRAPH, GRAPH.stat().st_mtime)


@lru_cache(maxsize=1)
def _read(path: Path, mtime: float) -> Graph:
    up: Index = defaultdict(list)
    down: Index = defaultdict(list)
    tables: dict[str, set[str]] = defaultdict(set)
    with path.open(newline="") as f:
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


def _next(node: str, index: Index, graph: Graph) -> list[Edge]:
    """Aretes qui partent de `node` : les siennes et celles de toute sa table (`T.*`) ; pour
    `T.*`, celles de chaque colonne de la table."""
    table = _table(node)
    if node.endswith(".*"):
        return [e for n in sorted(graph.tables.get(table, ())) for e in index.get(n, ())]
    return index.get(node, []) + index.get(f"{table}.*", [])


def walk(node: str, graph: Graph, upstream: bool) -> list[list[Edge]]:
    """Aretes par niveau a partir de `node`, chaque noeud developpe une seule fois (les
    chargements incrementaux bouclent : T lit T)."""
    index = graph.up if upstream else graph.down
    levels, seen, frontier = [], {node}, [node]
    while frontier:
        level = list(dict.fromkeys(e for n in frontier for e in _next(n, index, graph)))
        nxt = [e.source if upstream else e.target for e in level]
        frontier = list(dict.fromkeys(n for n in nxt if n not in seen))
        seen.update(frontier)
        if level:
            levels.append(level)
    return levels


def report(column: str, upstream: bool) -> str:
    """Texte renvoye par trace_column (`upstream`) et find_impacts : les aretes par niveau, puis
    les extremites (origines sans source connue, ou colonnes que rien ne lit)."""
    graph = load()
    node = resolve(column, graph)
    index = graph.up if upstream else graph.down
    levels = walk(node, graph, upstream)
    date = datetime.fromtimestamp(GRAPH.stat().st_mtime).strftime("%d/%m/%Y %H:%M")
    title = "Sources" if upstream else "Impacts"
    head = f"{title} de `{node}` (graphe du {date}) :"
    if not levels:
        nothing = "aucune source : constante, ou table chargee hors des operations ELT."
        return f"{head} {nothing if upstream else 'aucune operation ni vue ne la lit.'}"
    reached = {e.source if upstream else e.target for level in levels for e in level}
    ends = sorted(n for n in reached if not _next(n, index, graph))
    arrow = "<-" if upstream else "->"
    label = "Origines" if upstream else "Colonnes finales"
    more = " …" if len(ends) > 30 else ""
    lines = [head, "", f"{label} : " + ", ".join(f"`{n}`" for n in ends[:30]) + more]
    kinds = {e.kind for level in levels for e in level}
    if kinds - {VALUE}:
        lines += [
            "",
            "`T.*` = toute la table T." + "".join(LEGEND[k] for k in sorted(kinds - {VALUE})),
        ]
    total = sum(map(len, levels))
    shown = 0
    for depth, level in enumerate(levels, 1):
        lines += ["", f"Niveau {depth}"]
        for e in level:
            a, b = (e.target, e.source) if upstream else (e.source, e.target)
            lines.append(f"- `{a}` {arrow} `{b}` — {e.via()}")
            shown += 1
            if sum(map(len, lines)) > MAX_CHARS:
                lines.append(f"\n… {total - shown} liens de plus : partir d'une colonne du "
                             "dernier niveau affiche.")  # fmt: skip
                return "\n".join(lines)
    return "\n".join(lines)


LEGEND = {
    FILTER: " Filtre : la colonne source choisit les lignes de la table cible (WHERE, jointure, "
    "GROUP BY) ; toute la table est donc touchee, get_operation montre la condition.",
    TABLE: " Niveau table : un `SELECT *` sur une table hors dictionnaire ; on sait quelle table "
    "alimente l'autre, pas quelles colonnes.",
}
