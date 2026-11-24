"""Graphe colonne -> colonne de toutes les operations ELT et des vues, ecrit par
`vivia-lineage-coverage`. Parcouru vers l'amont par `trace_column`, vers l'aval par
`find_impacts`."""

import csv
from collections import defaultdict
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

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

    def via(self) -> str:
        if self.chain == VIEW:
            return f"vue {self.flow}"
        return f"flux {self.flow} op {self.operation_nr} (chaine {self.chain})"


def indexes() -> tuple[Index, Index]:
    """(amont, aval) : aretes par colonne cible, puis par colonne source. Relu s'il change."""
    if not GRAPH.exists():
        raise ValueError(
            "Graphe de lineage absent : lancer `vivia-lineage-coverage` (run complet)."
        )
    return _read(GRAPH, GRAPH.stat().st_mtime)


@lru_cache(maxsize=1)
def _read(path: Path, mtime: float) -> tuple[Index, Index]:
    up: Index = defaultdict(list)
    down: Index = defaultdict(list)
    with path.open(newline="") as f:
        for s, t, chain, flow, nr in list(csv.reader(f))[1:]:
            edge = Edge(s, t, chain, flow, int(nr))
            up[t].append(edge)
            down[s].append(edge)
    return dict(up), dict(down)


def resolve(column: str, nodes: set[str]) -> str:
    """`SCHEMA.TABLE.COLONNE` ou `TABLE.COLONNE` -> noeud du graphe, ou LookupError qui dit
    quoi essayer."""
    name = column.strip().replace('"', "").upper()
    if name.count(".") not in (1, 2):
        raise ValueError(f"`{column}` : attendu TABLE.COLONNE ou SCHEMA.TABLE.COLONNE.")
    found = [name] if name in nodes else [n for n in nodes if n.endswith("." + name)]
    if len(found) == 1:
        return found[0]
    if found:
        raise LookupError(f"`{column}` ambigu, preciser le schema : {', '.join(sorted(found))}.")
    table = name.rsplit(".", 1)[0]
    near = sorted(n for n in nodes if n.rsplit(".", 1)[0].endswith(table))[:15]
    if near:
        raise LookupError(
            f"`{column}` absente du graphe. Colonnes de la table : {', '.join(near)}."
        )
    raise LookupError(
        f"`{table}` absente du graphe : aucune operation ni vue ne la lit ni ne l'ecrit "
        "(verifier le nom avec search_objects)."
    )


def walk(node: str, index: Index, upstream: bool) -> list[list[Edge]]:
    """Aretes par niveau a partir de `node`, chaque colonne developpee une seule fois (les
    chargements incrementaux bouclent : T lit T)."""
    levels, seen, frontier = [], {node}, [node]
    while frontier:
        level = [e for n in frontier for e in index.get(n, ())]
        nxt = [e.source if upstream else e.target for e in level]
        frontier = list(dict.fromkeys(n for n in nxt if n not in seen))
        seen.update(frontier)
        if level:
            levels.append(level)
    return levels


def report(column: str, upstream: bool) -> str:
    """Texte renvoye par trace_column (`upstream`) et find_impacts : les aretes par niveau, puis
    les extremites (origines sans source connue, ou colonnes que rien ne lit)."""
    up, down = indexes()
    node = resolve(column, up.keys() | down.keys())
    index = up if upstream else down
    levels = walk(node, index, upstream)
    date = datetime.fromtimestamp(GRAPH.stat().st_mtime).strftime("%d/%m/%Y %H:%M")
    title = "Sources" if upstream else "Impacts"
    head = f"{title} de `{node}` (graphe du {date}) :"
    if not levels:
        nothing = "aucune source : constante, ou table chargee hors des operations ELT."
        return f"{head} {nothing if upstream else 'aucune operation ni vue ne la lit.'}"
    reached = {e.source if upstream else e.target for level in levels for e in level}
    ends = sorted(n for n in reached if n not in index)
    arrow = "<-" if upstream else "->"
    label = "Origines" if upstream else "Colonnes finales"
    more = " …" if len(ends) > 30 else ""
    lines = [head, "", f"{label} : " + ", ".join(f"`{n}`" for n in ends[:30]) + more]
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
