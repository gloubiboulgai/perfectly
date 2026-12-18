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
import io
import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from vivia.display import Display, lineage, table
from vivia.lineage import FILTER, JOIN, TABLE, VALUE
from vivia.oracle.format import MAX_CHARS, markdown_table
from vivia.oracle.framework import DATA_SCHEMAS, VARIANT_SUFFIX, base_name

GRAPH = Path("artifacts/lineage/edges.csv")
VIEW = "VUE"  # `chain` d'une arete issue du texte d'une vue (`flow` = SCHEMA.VUE)
DATA = frozenset({VALUE, TABLE})  # liens qui portent des valeurs
FILTERS = frozenset({FILTER, JOIN})  # liens qui choisissent des lignes (d'une colonne : sa valeur)
ANY = DATA | FILTERS
EDGE_COLUMNS = ["niveau", "nature", "source", "cible", "chaine", "flux", "op"]
SHOWN = 30  # noms affiches au plus dans une liste
DETAILED = 50  # liens detailles au modele, ou lignes de resume, au plus ; au-dela, resume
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
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:  # graphe ecrit sous Windows avant le 03/12/2026 : cp1252
        text = data.decode("cp1252")
    for row in list(csv.reader(io.StringIO(text, newline="")))[1:]:
        source, target, chain, flow, nr, *kind = row  # sans nature : graphe d'avant les filtres
        edge = Edge(source, target, chain, flow, int(nr), *kind)
        up[edge.target].append(edge)
        down[edge.source].append(edge)
        for node in (edge.source, edge.target):
            tables[_table(node)].add(node)
    return Graph(dict(up), dict(down), dict(tables))


def _table(node: str) -> str:
    return node.rsplit(".", 1)[0]


def _named(table: str, graph: Graph) -> list[str]:
    """Les tables du graphe que designe `table`, avec ou sans schema. Le build ramene une
    variante (SDATRG.T$V) a sa table et replie une vue d'interface (SDEINT.V_T$C) sur la sienne :
    absente du graphe, une variante designe la table de son schema, une vue celles de son nom
    commun dans sa zone. Un schema ecrit n'est jamais remplace par un autre hors de ces cas."""
    found = [t for t in graph.tables if t == table or t.endswith("." + table)]
    schema, _, bare = table.rpartition(".")
    if found:
        return found
    if schema and not schema.endswith("INT"):
        same = f"{schema}.{re.sub(VARIANT_SUFFIX, '', bare)}"  # NOSONAR
        return [same] if same in graph.tables else []
    base = base_name(table)
    if base == bare:
        return []
    return [t for t in graph.tables if t.startswith(schema[:3]) and t.endswith("." + base)]


def resolve(column: str, graph: Graph) -> str:
    """`SCHEMA.TABLE.COLONNE` ou `TABLE.COLONNE` -> noeud du graphe, ou LookupError qui dit
    quoi essayer. `TABLE.*` designe toutes les colonnes de la table (`_next`). Une colonne d'une
    table connue seulement au niveau table (`T.*`) est acceptee : son parcours passe par ce
    niveau. Une vue d'interface designe sa table."""
    name = column.strip().replace('"', "").upper()
    if name.count(".") not in (1, 2):
        raise ValueError(f"`{column}` : attendu TABLE.COLONNE, SCHEMA.TABLE.COLONNE ou TABLE.*.")
    nodes = graph.up.keys() | graph.down.keys()
    table, col = name.rsplit(".", 1)
    tables = _named(table, graph)
    found = [n for t in tables if (n := f"{t}.{col}") in nodes or col == "*"]
    if not found:  # pas de lien a la colonne, mais peut-etre a toute sa table
        found = [f"{t}.{col}" for t in tables if f"{t}.*" in nodes]
    if len(found) == 1:
        return found[0]
    if found:
        raise LookupError(f"`{column}` ambigu, preciser le schema : {', '.join(sorted(found))}.")
    near = sorted(n for n in nodes if _table(n) in tables)[:15]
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
    # Un depart `T.*` developpe d'un coup toutes les colonnes de T : aucune ne l'est une seconde
    # fois, quand T se lit elle-meme (chargement incremental).
    whole = {n for s in frontier if s.endswith(".*") for n in graph.tables.get(_table(s), ())}
    levels, seen = [], set(frontier) | whole
    while frontier:
        level = list(dict.fromkeys(e for n in frontier for e in _next(n, index, graph, kinds)))
        frontier = [n for n in dict.fromkeys(_end(e, upstream) for e in level) if n not in seen]
        seen.update(frontier)
        if level:
            levels.append(level)
    return levels


def report(
    column: str, upstream: bool, zoom: str | None = None, by_operation: bool = False
) -> Display:
    """Texte renvoye par trace_column (`upstream`) et find_impacts : d'abord les valeurs (liens
    par niveau, extremites), puis les lignes (filtres qui touchent ce chemin). La partie lignes,
    courte, est toujours affichee ; la partie valeurs est coupee si elle depasse.

    Au-dela de `DETAILED` liens, un resume par chaine remplace le detail (par flux s'il n'y a
    qu'une chaine) ; `zoom` ('CHAINE', puis 'CHAINE.FLUX') ne garde que les liens d'une chaine
    ou d'un flux. Tous les liens du zoom, sans coupe, vont a l'utilisateur : ceux de valeur en
    graphe de colonnes, tous (filtres compris) dans le tableau a cote.

    `by_operation` : le detail groupe par operation (`_by_operation`), a comparer au bench avec
    le format par niveau (serveur `vivia.mcp_v2`). Le resume et l'affichage ne changent pas."""
    graph = load()
    node = resolve(column, graph)
    levels = walk([node], graph, upstream)
    distance, pairs = _drawn(node, levels, upstream)
    index = _index(graph, upstream)
    path = [node, *(_end(e, upstream) for level in levels for e in level)]
    filters = list(dict.fromkeys(e for n in path for e in _next(n, index, graph, FILTERS)))
    zoom = (zoom or "").strip().upper()
    kind, scope = "Sources" if upstream else "Impacts", f", zoom {zoom}" if zoom else ""
    title = f"{kind} de {node}{scope} (graphe du {built()})"
    head = f"{kind} de `{node}`{scope} (graphe du {built()}) :"
    if not levels and not filters:
        nothing = "aucune source : constante, ou table chargee hors des operations ELT."
        return Display(f"{head} {nothing if upstream else 'aucune operation ni vue ne la lit.'}")
    if zoom:
        levels, filters = _zoom(zoom, levels, filters)
    edges = [(depth, *_edge(e)) for depth, level in enumerate(levels, 1) for e in level]
    edges += [(None, *_edge(e)) for e in filters]
    links = [e for level in levels for e in level] + filters
    by_chain = not zoom and len({e.chain for e in links}) > 1
    groups = _groups(links, by_chain)
    if len(links) > DETAILED and len(groups) > 1:
        tool = "trace_column" if upstream else "find_impacts"
        summary = _summary(groups, levels, upstream, by_chain)
        why = f"{len(links)} liens, trop pour les detailler : resume par "
        why += "chaine" if by_chain else "flux"
        hint = f'Detailler : {tool}("{node}", zoom="<zoom>").'
        text = f"{head} {why}.\n\n{summary}\n\n{hint}"
    elif by_operation:
        text = _by_operation(head, levels, filters, graph, upstream)
    else:
        rows = _rows(filters, graph, upstream)
        values = _values(levels, graph, upstream, MAX_CHARS - len("\n".join(rows)))
        text = "\n".join([head, *values, *rows])
    detail = table(text, title, EDGE_COLUMNS, edges)
    ops: dict[tuple[str, str], list[str]] = defaultdict(list)  # operations de chaque lien
    for e in (e for level in levels for e in level):
        for p in pairs[e]:
            ops[p].append(e.via())
    if not ops:  # filtres seulement
        return detail
    drawn = [(s, t, "\n".join(dict.fromkeys(ops[s, t]))) for s, t in sorted(ops)]
    ids = sorted({node, *(n for s, t, _ in drawn for n in (s, t))}, key=lambda n: (distance[n], n))
    nodes = [
        {
            "id": n,
            "zone": _zone(_table(n)),
            "level": distance[n],
            "table": _table(n),
        }
        for n in ids
    ]
    return lineage(text, title, nodes, drawn, upstream, detail)


def _drawn(
    start: str, levels: list[list[Edge]], upstream: bool
) -> tuple[dict[str, int], dict[Edge, list[tuple[str, str]]]]:
    """Pour le graphe de colonnes : la distance de chaque noeud a `start` (la premiere, comme
    `walk`), et pour chaque arete ses liens (source, cible) entre noeuds atteints. Le cote proche
    d'une arete est le noeud du niveau precedent qui l'a developpee (`_next`) : son extremite
    meme, ou une colonne de sa table quand l'un des deux est `T.*`. Calcule avant un zoom : les
    distances restent celles du lignage entier."""
    distance = {start: 0}
    pairs: dict[Edge, list[tuple[str, str]]] = {}
    for depth, level in enumerate(levels, 1):
        frontier: dict[str, list[str]] = defaultdict(list)  # noeuds du niveau precedent par table
        for n, d in distance.items():
            if d == depth - 1:
                frontier[_table(n)].append(n)
        for e in level:
            far, near = _end(e, upstream), _end(e, not upstream)
            by = [n for n in frontier[_table(near)] if n == near or _whole(n, near)]
            distance.setdefault(far, depth)
            pairs[e] = [(far, n) if upstream else (n, far) for n in by]
    return distance, pairs


def _whole(a: str, b: str) -> bool:
    """L'un des deux noeuds designe toute la table de l'autre (`T.*`)."""
    return (a.endswith(".*") or b.endswith(".*")) and _table(a) == _table(b)


def built() -> str:
    """Date du graphe : un lignage dit de quand il date."""
    return datetime.fromtimestamp(GRAPH.stat().st_mtime).strftime("%d/%m/%Y %H:%M")


def table_links(
    name: str, upstream: bool
) -> tuple[str, list[tuple[str, str, str, str]], dict[str, str]]:
    """Le lignage colonne de toutes les colonnes de la table `name`, filtres compris, ramene aux
    tables : (table, liens (source, cible, chaine, operation), zones). Une table n'y entre que
    par les colonnes vraiment lues, jamais par une autre colonne d'une table intermediaire.
    Chaque table garde son nom `SCHEMA.TABLE` : SDESTG.T et SDETRG.T sont deux noeuds ; une vue
    d'interface (SDEINT.V_T) est repliee sur sa table par le build. Zone : celle du schema
    (SDETRG -> SDE)."""
    graph = load()
    found = _named(name.strip().replace('"', "").upper(), graph)
    if len(found) > 1:
        raise LookupError(f"`{name}` ambigu, preciser le schema : {', '.join(sorted(found))}.")
    if not found:
        raise LookupError(
            f"`{name}` absente du graphe : aucune operation ni vue ne la lit ni ne l'ecrit "
            "(verifier le nom avec search_objects)."
        )
    root = found[0]
    links, tables = set(), {root}
    for e in (e for level in walk(sorted(graph.tables[root]), graph, upstream, ANY) for e in level):
        source, target = _table(e.source), _table(e.target)
        tables.update((source, target))
        links.add((source, target, e.chain, e.via()))
    zones = {t: zone for t in tables if (zone := _zone(t))}
    return root, sorted(links), zones


def _zone(table: str) -> str | None:
    """SDE pour SDETRG.T ; None hors des schemas de donnees (zone inconnue)."""
    schema, dot, _ = table.partition(".")
    return schema[:3] if dot and re.match(DATA_SCHEMAS, schema) else None  # NOSONAR


def _edge(e: Edge) -> tuple:
    return e.kind, e.source, e.target, e.chain, e.flow, e.operation_nr


def _zoom(
    zoom: str, levels: list[list[Edge]], filters: list[Edge]
) -> tuple[list[list[Edge]], list[Edge]]:
    """Les liens de la chaine ou du flux `zoom` ('CHAINE' ou 'CHAINE.FLUX'). Un niveau vide
    reste a sa place : les suivants gardent leur distance a la colonne de depart."""
    chain, _, flow = zoom.partition(".")

    def kept(e: Edge) -> bool:
        return e.chain == chain and flow in ("", e.flow)

    zoomed = [[e for e in level if kept(e)] for level in levels]
    rows = [e for e in filters if kept(e)]
    if any(zoomed) or rows:
        return zoomed, rows
    every = [e for level in levels for e in level] + filters
    flows = sorted({f"{e.chain}.{e.flow}" for e in every if e.chain == chain})
    known = f"Flux de {chain} : " if flows else "Chaines : "
    found = flows or sorted({e.chain for e in every})
    raise LookupError(f"zoom `{zoom}` absent de ce lignage. {known}{', '.join(found)}.")


def _groups(links: list[Edge], by_chain: bool) -> dict[str, list[Edge]]:
    """Les liens par valeur de `zoom` : la chaine, ou 'CHAINE.FLUX'."""
    groups: dict[str, list[Edge]] = defaultdict(list)
    for e in links:
        groups[e.chain if by_chain else f"{e.chain}.{e.flow}"].append(e)
    return groups


def _summary(
    groups: dict[str, list[Edge]], levels: list[list[Edge]], upstream: bool, by_chain: bool
) -> str:
    """Une ligne par chaine ou par flux, la plus proche de la colonne de depart d'abord."""
    depth = {e: d for d, level in enumerate(levels, 1) for e in level}
    rows = []
    for zoom, edges in groups.items():
        values = [_end(e, upstream) for e in edges if e.kind not in FILTERS]
        near = min((depth[e] for e in edges if e in depth), default=None)
        flows = [len({e.flow for e in edges})] if by_chain else []
        tables = len({_table(_end(e, upstream)) for e in edges})
        columns = len({n for n in values if not n.endswith(".*")})
        rows.append((zoom, near, *flows, tables, columns, len(edges) - len(values)))
    rows.sort(key=lambda r: (r[1] is None, r[1] or 0, r[0]))
    head = ["zoom", "niveau", *(["flux"] if by_chain else []), "tables", "colonnes", "filtres"]
    legend = ("niveau : distance a la colonne de depart (1 : lien direct) ; filtres : liens qui "
              "choisissent des lignes.")  # fmt: skip
    return f"{markdown_table(head, rows, DETAILED)}\n\n{legend}"


def _values(levels: list[list[Edge]], graph: Graph, upstream: bool, budget: int) -> list[str]:
    title = "Origines des valeurs" if upstream else "Valeurs touchees"
    if not any(levels):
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
        if not level:  # vide apres un zoom
            continue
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
        found = [f"- `{e.source}` {_verb(e)} `{_filtered(e)}` — {e.via()}" for e in filters]
        return ["", "## Filtres", "", FILTERS_UP, *_capped(found)]
    found = [f"- `{_filtered(e)}` {_verb(e)}e par `{e.source}` — {e.via()}" for e in filters]
    lines = ["", "## Lignes touchees", "", ROWS_DOWN, *_capped(found)]
    if below := _below(filters, graph):
        lines += ["", f"Tables alimentees par ces tables ({len(below)}) : {_names(sorted(below))}"]
    return lines


def _by_operation(
    head: str, levels: list[list[Edge]], filters: list[Edge], graph: Graph, upstream: bool
) -> str:
    """Le detail groupe par operation, dans l'ordre du lignage : l'agent lit le SQL operation par
    operation (`get_operation`). Une colonne n'est ecrite en entier qu'une fois par operation :
    ses colonnes cibles par leur seul nom quand l'operation n'ecrit qu'une table."""
    index = _index(graph, upstream)
    reached = {_end(e, upstream) for level in levels for e in level}
    ends = sorted(n for n in reached if not _next(n, index, graph, DATA))
    label = "Origines" if upstream else "Colonnes finales"
    lines = [head, f"{label} : {_names(ends) or 'aucune'}"]
    depth: dict[tuple[str, str, int], int] = {}
    links: dict[tuple[str, str, int], list[Edge]] = defaultdict(list)
    for d, level in enumerate(levels, 1):
        for e in level:
            depth.setdefault(_op(e), d)
            links[_op(e)].append(e)
    for e in filters:
        depth.setdefault(_op(e), len(levels) + 1)
        links[_op(e)].append(e)
    for done, op in enumerate(sorted(links, key=lambda o: (depth[o], o))):
        found = links[op]
        written = {_table(e.target) for e in found if e.kind not in FILTERS}
        alone = len(written) == 1
        where = found[0].via() + (f" -> `{next(iter(written))}`" if alone else "")
        block = ["", f"### {where}"]
        grouped: dict[str, list[str]] = defaultdict(list)  # colonne ecrite en entier -> autres
        for e in (e for e in found if e.kind not in FILTERS):
            target = e.target.rsplit(".", 1)[1] if alone else e.target
            key, other = (target, e.source) if upstream else (e.source, target)
            grouped[key].append(other)
        arrow = "<-" if upstream else "->"
        for key, others in grouped.items():
            shown = key if upstream and alone else f"`{key}`"
            block.append(f"- {shown} {arrow} {', '.join(dict.fromkeys(others))}")
        for kind in (FILTER, JOIN):
            sources = sorted({e.source for e in found if e.kind == kind})
            if sources:
                touched = sorted({_filtered(e) for e in found if e.kind == kind})
                verb = "jointure" if kind == JOIN else "filtre"
                block.append(f"- lignes de {', '.join(touched)} : {verb} sur {', '.join(sources)}")
        if sum(map(len, lines + block)) > MAX_CHARS:
            lines.append(f"\n… {len(links) - done} operations de plus : zoomer.")
            break
        lines += block
    if filters:
        lines += ["", FILTERS_UP if upstream else ROWS_DOWN]
    if not upstream and (below := _below(filters, graph)):
        lines.append(f"Tables alimentees par ces tables ({len(below)}) : {_names(sorted(below))}")
    return "\n".join(lines)


def _op(e: Edge) -> tuple[str, str, int]:
    return e.chain, e.flow, e.operation_nr


def _below(filters: list[Edge], graph: Graph) -> set[str]:
    """Les tables alimentees, directement ou non, par les tables que `filters` filtrent."""
    filtered = {_table(e.target) for e in filters}
    return {_table(e.target) for level in walk({e.target for e in filters}, graph, False, ANY)
            for e in level} - filtered  # fmt: skip


def _verb(e: Edge) -> str:
    return "joint" if e.kind == JOIN else "filtre"


def _filtered(e: Edge) -> str:
    """La table filtree, ou la colonne dont une sous-requete est filtree."""
    return _table(e.target) if e.target.endswith(".*") else e.target


def _capped(lines: list[str]) -> list[str]:
    return lines[:SHOWN] + ([f"- … {len(lines) - SHOWN} de plus"] if len(lines) > SHOWN else [])


def _names(names: list[str]) -> str:
    return ", ".join(f"`{n}`" for n in names[:SHOWN]) + (" …" if len(names) > SHOWN else "")
