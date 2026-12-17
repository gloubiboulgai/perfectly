"""Couverture du lignage colonne (lecture seule), sur le rapport de `vivia-lineage-build`.

Pre-vol du corpus (forme des cibles, type d'instruction), colonnes cibles rattachees a une
source (par operation, puis par table, avec la raison de chaque colonne sans source), tables
hors dictionnaire, chaines remontees jusqu'en SDATRG/SDAINT (par colonne, par zone et par
chaine ETL), ecarts avec V_M_TRAC_DATA (par cible) et avec ALL_DEPENDENCIES (par vue), modes
d'echec et echantillon a relire. Sorties dans `OUT`.
"""

import csv
import json
import re
import statistics
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from sqlglot import exp

from vivia.lineage import CONSTANT, FILTER, JOIN, TABLE, UNRESOLVED, VALUE, build, prepare
from vivia.lineage.build import ALL, LOAD_SECONDS, REPORT, op_id, same_table, state, target_of
from vivia.lineage.graph import GRAPH, VIEW
from vivia.oracle import client, framework
from vivia.oracle.framework import base_name

OUT = Path("artifacts/lineage_coverage")
SAMPLES = 10  # operations exportees dans sample/

# Tables lues par les vues selon Oracle (niveau table), synonymes resolus vers leur table.
VIEW_DEPENDENCIES = (
    "SELECT d.owner || '.' || d.name, "
    "NVL(s.table_owner, d.referenced_owner) || '.' || NVL(s.table_name, d.referenced_name) "
    "FROM all_dependencies d LEFT JOIN all_synonyms s ON d.referenced_type = 'SYNONYM' "
    "AND s.owner = d.referenced_owner AND s.synonym_name = d.referenced_name "
    f"WHERE d.type = 'VIEW' AND REGEXP_LIKE(d.owner, '{framework.DATA_SCHEMAS}') "
    "AND d.referenced_type IN ('TABLE', 'VIEW', 'MATERIALIZED VIEW', 'SYNONYM')"
)
# Toutes les sources declarees, par cible (V_M_TRAC_DATA_ALL n'a pas de validity_end_date).
TRAC_DATA_ALL = "SELECT DISTINCT * FROM ({source})"

NOISE = {"DUAL", "ROWNUM", "LEVEL", "ROWID", "SYSDATE"}  # lus par le SQL, jamais dans TRAC_DATA

# Une chaine remonte jusqu'a la donnee brute, en SDATRG ou SDAINT. Toute autre table lue que rien
# n'ecrit, STG compris (table de travail d'un flux), la coupe : son ecrivain est hors corpus.
END_SCHEMAS = re.compile(r"^SDA(TRG|INT)$")  # NOSONAR


def is_end(name: str) -> bool:
    """Table ou colonne en SDATRG ou SDAINT : une chaine qui y arrive est complete."""
    return bool(END_SCHEMAS.match(name.split(".", 1)[0]))


def statement_kind(sql: str) -> str:
    """`plsql`... si non analysable, sinon le premier mot du code (hors commentaires et `(`)."""
    code = build.NOT_CODE.sub(" ", sql)
    word = re.match(r"[\s(]*(\w*)", code)[1].lower()  # type: ignore[index]  # NOSONAR
    return build.unsupported_kind(sql) or {"with": "select", "": "vide"}.get(word, word)


def preflight(ops: list[tuple], columns: dict) -> str:
    """Les trois faits que le corpus donne sans analyse : forme de la cible declaree, type
    d'instruction, formes non reconnues. Imprime avant l'analyse, donc disponible meme si
    elle echoue ensuite."""
    owners = build.owners_index(columns)
    kinds: Counter = Counter()
    cibles: Counter = Counter()
    formes: Counter = Counter()
    ambigues = []
    for op in ops:
        cible, sql = (op[4] or "").strip().upper(), op[5] or ""
        kinds[statement_kind(sql)] += 1
        formes.update(build.odd_templates(sql))
        if not cible:
            cibles["absente"] += 1
        elif "." in cible:
            cibles["qualifiee"] += 1
        else:
            candidats = [o for o in owners.get(cible, []) if o.endswith("TRG")] or owners.get(
                cible, []
            )
            if len(candidats) == 1:
                cibles["resolue par le dictionnaire"] += 1
            elif candidats:
                cibles["ambigue (plusieurs schemas)"] += 1
                ambigues.append(f"{op_id(op)} -> {cible} dans {', '.join(candidats)}")
            else:
                cibles["hors dictionnaire"] += 1
    n = len(ops) or 1
    lines = [f"Pre-vol sur {len(ops)} operations", "", "Table cible declaree (M_OPERATION) :"]
    lines += [f"  {k:30} {v:6}  {v / n:4.0%}" for k, v in cibles.most_common()]
    lines += [f"    ex. {x}" for x in ambigues[:5]]
    lines += ["", "Type d'instruction :"]
    lines += [f"  {k:30} {v:6}  {v / n:4.0%}" for k, v in kinds.most_common()]
    lines += ["", "Formes non reconnues par le masquage (#..., &var) :"]
    lines += [f"  {v:4} x {k}" for k, v in formes.most_common(10)] or ["  aucune"]
    return "\n".join(lines)


def measure(row: dict) -> dict:
    """Une ligne du rapport, completee de sa couverture : colonnes de la cible avec une source,
    derriere un `*` ou sans source ; tables lues hors dictionnaire. Etat `build.init` requis
    (dictionnaire)."""
    if row["statut"] not in ("ok", "vide", "sans_cible"):
        return row
    edges = row["aretes"]
    # Par nom de colonne : l'INSERT peut nommer sa table sans schema alors que la cible est
    # resolue avec (INSERT INTO T vs SDETRG.T), les noms de table ne se comparent donc pas.
    # Seuls les liens de valeur donnent une source a une colonne ; un lien `table` (un `*` sur
    # une table hors dictionnaire) couvre des colonnes inconnues de la cible.
    sources: dict[str, set[str]] = {}
    for source, target, kind in edges:
        if kind == VALUE:
            sources.setdefault(target.rsplit(".", 1)[-1], set()).add(source)
    behind_star = any(kind == TABLE for *_, kind in edges)
    target = target_of(row["cible"]) or None
    names = []
    if target:
        names = state["schema"].column_names(
            exp.to_table(prepare(target, state["schema"]), dialect="oracle")
        )
    wanted = names or list(sources)
    missing = [c for c in wanted if c not in sources]
    star = [c for c in wanted if any(s.endswith(".*") for s in sources.get(c, ()))]
    star += missing if behind_star else []  # peut-etre derriere le `*` : pas une absence
    none = [] if behind_star else missing
    dl = [c for c in wanted if c.startswith("DL_")]
    tables = {source.rsplit(".", 1)[0] for source, *_ in edges}  # filtres compris
    unknown = sorted(
        t for t in tables if t.rsplit(".", 1)[-1] not in state["owners"] and t.upper() not in NOISE
    )
    return row | {
        "colonnes": len(wanted),
        "exactes": len(wanted) - len(star) - len(none),
        "etoile": len(star),
        "sans_source": len(none),
        "colonnes_sans_source": none,
        "dl": len(dl),  # colonnes techniques de chargement (DL_), souvent des constantes
        "dl_avec_source": len([c for c in dl if c not in none and c not in star]),
        "inconnues": unknown,
    }


def summarize(rows: list[dict]) -> str:
    n = len(rows)
    count = Counter(r["statut"].split(":")[0] for r in rows)
    lines = [f"{n} operations"] + [f"  {k:15} {v:6}  {v / n:4.0%}" for k, v in count.most_common()]
    unsupported = Counter(r["statut"] for r in rows if r["statut"].startswith("non_analysable"))
    lines += [f"    {k} : {v}" for k, v in unsupported.most_common()]

    ok = [r for r in rows if r["statut"] in ("ok", "vide")]
    total = sum(r["colonnes"] for r in ok) or 1
    lines += ["", f"Colonnes cibles, par operation (une table ecrite par n operations compte "
              f"n fois) : {total}"]  # fmt: skip
    for key, label in (("exactes", "avec source"), ("etoile", "derriere un * non developpe"),
                       ("sans_source", "sans source (constante ou echec)")):  # fmt: skip
        part = sum(r[key] for r in ok)
        lines.append(f"  {label:36} {part:7}  {part / total:4.0%}")
    dl = sum(r.get("dl", 0) for r in ok)
    metier, metier_ok = total - dl, sum(r["exactes"] - r.get("dl_avec_source", 0) for r in ok)
    lines.append(f"  dont colonnes DL_ (chargement) : {dl} ; hors DL_ : {metier_ok}/{metier} "
                 f"avec source ({metier_ok / max(metier, 1):.0%})")  # fmt: skip
    full = sum(1 for r in ok if r["colonnes"] and r["exactes"] == r["colonnes"])
    lines.append(f"  operations dont toutes les colonnes ont une source : {full}/{len(ok)}")
    # SELECT seul ecrit par l'outil ETL : une expression sans alias qui nomme une colonne cible
    # prend celle de sa position. Juste seulement si l'outil range aussi par position.
    placed = [r for r in ok if r.get("par_position")]
    count = sum(len(r["par_position"]) for r in placed)
    lines.append(f"  colonnes rangees par position, sans alias qui les nomme (supposition) : "
                 f"{count} dans {len(placed)} operations")  # fmt: skip

    times = sorted(r["secondes"] for r in rows if "secondes" in r)
    if times:
        p95 = times[int(len(times) * 0.95) - 1]
        lines += ["", f"Temps par operation : mediane {statistics.median(times)} s, "
                  f"p95 {p95} s, max {times[-1]} s"]  # fmt: skip
    slow = sorted((r for r in rows if "secondes" in r), key=lambda r: -r["secondes"])[:5]
    lines += [f"  {r['secondes']:>7} s  {r['lignes']:>5} lignes  {r['op']}" for r in slow]

    # Le graphe se raccorde-t-il ? Une table lue que rien n'ecrit est la donnee brute (SDATRG,
    # SDAINT) ou une chaine coupee (PL/SQL, echec, hors perimetre).
    links = [a for r in rows for a in r.get("aretes", ())]
    written = {t.rsplit(".", 1)[0] for _, t, *_ in links}
    read = Counter(s.rsplit(".", 1)[0] for s, *_ in links)
    kinds = Counter(a[2] if len(a) > 2 else VALUE for a in links)
    lines += ["", f"Graphe : {len(links)} liens colonne ; tables lues alimentees par une "
              f"operation ou une vue : {len(read.keys() & written)}/{len(read)}",
              f"  dont filtres (WHERE, GROUP BY...) : {kinds[FILTER]} ; jointures (ON) : "
              f"{kinds[JOIN]} ; "
              f"niveau table (* non developpe) : {kinds[TABLE]}"]  # fmt: skip
    # ALL_DEPENDENCIES ne connait que les objets compiles : les vues, pas les operations.
    views = sum(len(r.get("aretes", ())) for r in rows if r["op"].startswith(f"{VIEW}."))
    lines.append(f"  issus des vues, seuls visibles par ALL_DEPENDENCIES (niveau table) : "
                 f"{views}/{len(links)} ({views / max(len(links), 1):.0%})")  # fmt: skip
    cut = [(t, n) for t, n in read.most_common() if t not in written and not is_end(t)]
    lines.append("  tables lues mais jamais ecrites, hors SDATRG/SDAINT (chaines coupees) :")
    lines += [f"  {n:6} x {t}" for t, n in cut[:10]] or ["  aucune"]

    failed = [r for r in rows if r["statut"] == "erreur"]
    errors = Counter(r["message"] for r in failed)
    example = {r["message"]: r.get("contexte") for r in failed if r.get("contexte")}
    lines += ["", "Erreurs les plus frequentes (avec un extrait du SQL) :"]
    for message, count in errors.most_common(8):
        lines.append(f"  {count:4} x {message}")
        if message in example:
            lines.append(f"         ex. {example[message]}")
    odd = Counter(t for r in rows for t in r.get("templates", ()))
    lines += ["", "Formes non reconnues par le masquage (operations concernees) :"]
    lines += [f"  {v:4} x {k}" for k, v in odd.most_common(10)] or ["  aucune"]
    # Les formes non reconnues expliquent-elles les echecs ? Reponse chiffree, pas une intuition.
    with_form = sum(1 for r in failed if r.get("templates"))
    lines.append(
        f"  erreurs d'analyse portant une forme non reconnue : {with_form}/{len(failed) or 1}"
    )
    unknown = Counter(t for r in ok for t in r["inconnues"])
    lines += ["", "Tables lues absentes du dictionnaire :"]
    lines += [f"  {v:4} x {k}" for k, v in unknown.most_common(10)]
    return "\n".join(lines)


# Etat d'une colonne ecrite, de la mieux a la moins bien connue (colonnes.csv, avec son detail).
STATES = {
    "source": "avec source",
    "source_partielle": "avec source, mais une operation de sa table non analysee",
    "auto_alimentee": "ne lit qu'elle-meme (T.A <- T.A) : premier chargement hors corpus",
    "derriere_etoile": "derriere un * non developpe (table hors dictionnaire)",
    CONSTANT: "constante (litteral, SYSDATE, sequence, gabarit)",
    UNRESOLVED: "expression non suivie jusqu'a une table",
    "echec": "operation de la table non analysee (erreur, PL/SQL...)",
    "non_ecrite": "ecrite par aucune operation analysee (DEFAULT, NULL)",
}
FAILED = ("erreur", "timeout", "non_analysable")

type States = dict[str, dict[str, tuple[str, str]]]  # SCHEMA.TABLE -> colonne -> (etat, detail)


def _detail(items: set[str]) -> str:
    return " ; ".join(sorted(items)[:3]) + (" ..." if len(items) > 3 else "")


def column_states(rows: list[dict], columns: dict) -> States:
    """{SCHEMA.TABLE: {colonne: (etat, detail)}} des tables ecrites par une operation ou une vue,
    analysee ou non, sur tout le graphe : chaque colonne comptee une fois, quel que soit le
    nombre d'operations qui ecrivent sa table. Etat (`STATES`) : le premier qui s'applique ;
    detail : tables du `*`, expressions ou operations en cause. Une colonne avec source dont la
    table a une operation non analysee est `source_partielle` : celle-ci l'ecrit peut-etre aussi.
    Une colonne dont la seule source est elle-meme est `auto_alimentee`, avec pour detail les
    operations non analysees (PL/SQL...) de sa table, ou se cache peut-etre son premier
    chargement. Etat `build.init` requis."""
    fed: dict[str, set[str]] = {}  # table ecrite -> colonnes qui ont une source
    sources: dict[str, set[str]] = {}  # `T.COL` -> ses sources de valeur
    star: dict[str, set[str]] = {}  # `T.COL`, ou `T.*` pour toute la table -> tables du `*`
    unsourced: dict[str, dict[str, set[str]]] = {}  # `T.COL` -> {etat: expressions}
    failed: dict[str, set[str]] = {}  # table -> operations non analysees qui l'ecrivent
    for r in rows:
        if r["statut"].startswith(FAILED):
            if "." in (table := same_table(target_of(r["cible"]))):
                fed.setdefault(table, set())
                failed.setdefault(table, set()).add(f"{r['op']} ({r['statut']})")
            continue
        for source, target, kind in r.get("aretes", ()):
            table, column = target.rsplit(".", 1)
            known = fed.setdefault(table, set())
            if kind == TABLE or source.endswith(".*"):
                star.setdefault(target, set()).add(source.rsplit(".", 1)[0])
            elif kind == VALUE:
                known.add(column)
                sources.setdefault(target, set()).add(source)
        for target, kind, expr in r.get("ecrites_sans_source", ()):
            fed.setdefault(target.rsplit(".", 1)[0], set())
            text = expr if kind == CONSTANT else f"{expr} ({r['op']})"
            unsourced.setdefault(target, {}).setdefault(kind, set()).add(text)
    states: States = {}
    for table, known in fed.items():
        owner, _, name = table.partition(".")
        for column in columns.get(owner, {}).get(name, ()):
            node = f"{table}.{column}"
            behind = star.get(node, set()) | star.get(f"{table}.*", set())
            found = unsourced.get(node, {})
            alone = sources.get(node) == {node}  # T.A <- T.A seulement : historisation, MERGE
            state = (
                ("auto_alimentee", _detail(failed.get(table, set()))) if alone
                else ("source", "") if column in known and table not in failed
                else ("source_partielle", _detail(failed[table])) if column in known
                else ("derriere_etoile", _detail(behind)) if behind
                else (CONSTANT, _detail(found[CONSTANT])) if CONSTANT in found
                else (UNRESOLVED, _detail(found[UNRESOLVED])) if UNRESOLVED in found
                else ("echec", _detail(failed[table])) if table in failed
                else ("non_ecrite", "")
            )  # fmt: skip
            states.setdefault(table, {})[column] = state
    return states


def table_summary(states: States) -> str:
    count = Counter(s for cols in states.values() for s, _ in cols.values())
    total = sum(count.values())
    lines = [f"Colonnes des tables ecrites, chacune comptee une fois : {total} "
             f"({len(states)} tables)"]  # fmt: skip
    for key, label in STATES.items():
        lines.append(f"  {label:58} {count[key]:7}  {count[key] / max(total, 1):4.0%}")
    missing = {
        t: [c for c, (s, _) in cols.items() if s not in ("source", "source_partielle")]
        for t, cols in states.items()
    }
    dl = sum(c.startswith("DL_") for cols in missing.values() for c in cols)
    lines.append(f"  dont colonnes DL_ (chargement) sans source : {dl}")
    lines.append("  tables avec le plus de colonnes sans source (toutes, et pourquoi : "
                 "colonnes.csv) :")  # fmt: skip
    worst = sorted(((len(c), t, c) for t, c in missing.items() if c), reverse=True)[:10]
    lines += [
        f"  {n:6} x {t} : {', '.join(c[:6])}{' ...' if n > 6 else ''}" for n, t, c in worst
    ] or ["  aucune"]
    return "\n".join(lines)


type Guess = tuple[str, tuple[str, ...]]  # table supposee, candidats (la retenue en premier)
type Chain = tuple[str, frozenset[Guess]]  # rupture ("" : complete), suppositions de la chaine
type Links = dict[str, list[tuple[str, frozenset[Guess]]]]


class Upstream(NamedTuple):
    """Le graphe lu depuis l'aval, pour remonter les chaines."""

    values: Links  # `T.COL` -> ses sources (source vide : une constante)
    filters: Links  # `T` -> colonnes qui choisissent ses lignes
    unresolved: dict[str, set[str]]  # `T` -> colonnes de filtre non suivies, et leur operation
    written: set[str]  # tables ecrites par un lien


def _guesses(row: dict, *nodes: str) -> frozenset[Guess]:
    """Suppositions sur lesquelles reposent les tables de ces noeuds, dans cette operation."""
    found = row.get("suppositions", {})
    tables = {node.rsplit(".", 1)[0] for node in nodes}
    return frozenset((t, tuple(found[t])) for t in tables if t in found)


def upstream(rows: list[dict]) -> Upstream:
    graph = Upstream({}, {}, {}, set())
    for r in rows:
        for source, target, kind in r.get("aretes", ()):
            table = target.rsplit(".", 1)[0]
            graph.written.add(table)
            if kind == VALUE and not source.endswith(".*"):
                graph.values.setdefault(target, []).append((source, _guesses(r, source, target)))
            elif kind in (FILTER, JOIN):
                graph.filters.setdefault(table, []).append((source, _guesses(r, source, target)))
        for target, kind, expr in r.get("ecrites_sans_source", ()):
            if target.endswith(".*"):  # colonne de filtre non suivie
                graph.unresolved.setdefault(target[:-2], set()).add(f"{expr} ({r['op']})")
            elif kind == CONSTANT:
                graph.values.setdefault(target, []).append(("", _guesses(r, target)))
    return graph


def walker(
    graph: Upstream, states: States, filters: bool = False, stop: Callable[[str], bool] = is_end
) -> Callable[[str], Chain]:
    """Remonte la chaine d'une colonne : ses liens de valeur et, avec `filters`, les colonnes qui
    choisissent les lignes de chaque table du chemin. Complete (rupture vide) si chaque branche
    arrive a `stop` (par defaut SDATRG/SDAINT) ou a une constante ; sinon, la premiere colonne
    qui la casse et pourquoi. Chaque colonne n'est remontee qu'une fois, boucles comprises."""
    memo: dict[str, Chain] = {}
    pending: list[str] = []  # noeuds entres, pas encore memorises : leur boucle est en cours
    index: dict[str, int] = {}  # leur position dans `pending`

    def walk(node: str) -> tuple[str, frozenset[Guess], int]:
        """(rupture, suppositions, plus petite position atteinte dans `pending`). Une boucle (T
        lit T, un filtre sur sa propre table) n'est finie qu'avec son premier noeud entre : il a
        vu tout ce que voient les autres, son resultat vaut pour tous (Tarjan). Sans cela, rien
        en aval d'une boucle n'etait memorise, et la remontee doublait a chaque table."""
        if stop(node):
            return "", frozenset(), len(pending)
        if node in memo:
            return *memo[node], len(pending)
        if node in index:
            return "", frozenset(), index[node]
        here = index[node] = len(pending)
        pending.append(node)
        table, column = node.rsplit(".", 1)
        state, detail = states.get(table, {}).get(column, ("", ""))
        rupture, found, low = "", frozenset[Guess](), here
        links = [v for v in graph.values.get(node, []) if v[0] != node]  # T.A <- T.A : rien
        if state in ("", "source", CONSTANT) and links:
            if filters:
                links = links + graph.filters.get(table, [])
                if table in graph.unresolved:
                    rupture = f"{table}.* (filtre non suivi : {_detail(graph.unresolved[table])})"
            for source, guesses in links:
                found |= guesses
                if source:
                    broken, more, reached = walk(source)
                    rupture, found, low = rupture or broken, found | more, min(low, reached)
        elif state in ("", "source") and node in graph.values:
            rupture = f"{node} (ne lit qu'elle-meme)"
        elif state:
            rupture = f"{node} ({state}{' : ' + detail if detail else ''})"
        elif table in states or table in graph.written:
            rupture = f"{node} (sans source connue)"
        else:
            rupture = f"{node} (lue, jamais ecrite : ecrivain hors corpus)"
        if low == here:  # premier noeud entre de sa boucle, ou hors boucle
            for done in pending[here:]:
                memo[done] = (rupture, found)
                del index[done]
            del pending[here:]
        return rupture, found, low

    return lambda node: walk(node)[:2]


def chains(graph: Upstream, states: States, filters: bool = False) -> dict[str, Chain]:
    """{`T.COL`: (rupture, suppositions)} de chaque colonne des tables ecrites (`walker`)."""
    walk = walker(graph, states, filters)
    return {f"{t}.{c}": walk(f"{t}.{c}") for t, cols in states.items() for c in cols}


def doubt(guesses: frozenset[Guess]) -> str:
    """`oui` : une table choisie parmi plusieurs ; `seul_candidat` : nom absent du schema
    d'execution, une seule table le porte ; `non` : aucune supposition."""
    if not guesses:
        return "non"
    return "oui" if any(len(c) > 1 for _, c in guesses) else "seul_candidat"


def describe(guesses: frozenset[Guess]) -> str:
    texts = sorted(
        (len(c) == 1, f"{t} parmi {', '.join(c)}" if len(c) > 1 else f"{t} (seul candidat)")
        for t, c in guesses
    )
    return " ; ".join(t for _, t in texts[:5]) + (" ..." if len(texts) > 5 else "")


def write_columns(states: States, chain: dict[str, Chain], filtered: dict[str, Chain]) -> None:
    """colonnes.csv : chaque colonne des tables ecrites, son etat, sa chaine (valeurs, puis
    filtres compris) et ses suppositions."""
    with (OUT / "colonnes.csv").open("w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerow(("table", "colonne", "etat", "detail", "chaine", "rupture",
                      "chaine_filtres", "rupture_filtres", "suppose", "candidats"))  # fmt: skip
        for table, cols in sorted(states.items()):
            for column, (state, detail) in cols.items():
                rupture, guesses = chain[f"{table}.{column}"]
                rows_cut = filtered[f"{table}.{column}"][0]
                out.writerow((table, column, state, detail,
                              "coupee" if rupture else "complete", rupture,
                              "coupee" if rows_cut else "complete", rows_cut,
                              doubt(guesses), describe(guesses)))  # fmt: skip


def owner(rupture: str, writers: dict[str, set[str]]) -> str:
    """Chaines ETL qui ecrivent la table ou une chaine casse (`VUE` : une vue)."""
    table = rupture.split(" ", 1)[0].rsplit(".", 1)[0]
    return ", ".join(sorted(writers.get(table, ()))) or "hors corpus"


def chain_summary(
    chain: dict[str, Chain], filtered: dict[str, Chain], writers: dict[str, set[str]]
) -> str:
    zones: dict[str, list[str]] = {}
    for node in chain:
        zones.setdefault(node.split(".")[0][:3], []).append(node)
    lines = ["Chaines completes, jusqu'en SDATRG/SDAINT ou a une constante (toutes : "
             "colonnes.csv) :", f"  {'zone':6}{'colonnes':>9}{'completes':>11}"
             f"{'+ sans supposition':>20}{'+ aucune a plusieurs candidats':>32}"
             f"{'filtres compris':>17}"]  # fmt: skip
    for zone, nodes in sorted(zones.items(), key=lambda z: (z[0] != "DMD", z[0])):
        n = len(nodes)
        full = [chain[x][1] for x in nodes if not chain[x][0]]
        sure = sum(1 for g in full if not g)
        single = sum(1 for g in full if doubt(g) != "oui")
        rows_ok = sum(1 for x in nodes if not filtered[x][0])
        lines.append(f"  {zone:6}{n:9}{len(full) / n:11.0%}{sure / n:20.0%}{single / n:32.0%}"
                     f"{rows_ok / n:17.0%}")  # fmt: skip
    ruptures = Counter(rupture for rupture, _ in chain.values() if rupture)
    lines.append("  ruptures qui coupent le plus de chaines (colonnes concernees) :")
    lines += [f"  {n:6} x {r}" for r, n in ruptures.most_common(10)] or ["  aucune"]
    by_owner = Counter(owner(rupture, writers) for rupture, _ in chain.values() if rupture)
    lines.append("  chaines ETL ou elles se trouvent (colonnes concernees) :")
    lines += [f"  {n:6} x {o}" for o, n in by_owner.most_common(10)] or ["  aucune"]
    rows_only = Counter(filtered[x][0] for x in chain if filtered[x][0] and not chain[x][0])
    lines.append("  ruptures des seuls filtres (colonnes completes par leurs valeurs) :")
    lines += [f"  {n:6} x {r}" for r, n in rows_only.most_common(10)] or ["  aucune"]
    multiple = Counter(g for _, gs in chain.values() for g in gs if len(g[1]) > 1)
    lines.append("  suppositions a plusieurs candidats (colonnes concernees) :")
    lines += [f"  {n:6} x {t} parmi {', '.join(c)}" for (t, c), n in multiple.most_common(10)] or [
        "  aucune"
    ]
    return "\n".join(lines)


def etl_chain(op: str) -> str:
    """Chaine ETL d'une operation `CHAINE.FLUX.N` ; `VUE` pour une vue."""
    return op.split(".", 1)[0]


def writes(row: dict) -> set[str]:
    """Tables qu'ecrit une ligne du rapport : celles de ses liens, ou sa cible si elle n'est pas
    analysee. Etat `build.init` requis."""
    if row["statut"].startswith(FAILED):
        table = same_table(target_of(row["cible"]))
        return {table} if "." in table else set()
    targets = [t for _, t, _ in row.get("aretes", ())]
    targets += [t for t, _, _ in row.get("ecrites_sans_source", ())]
    return {t.rsplit(".", 1)[0] for t in targets}


def reads(row: dict) -> set[str]:
    """Tables que lit une ligne du rapport, pour ses valeurs comme pour ses filtres."""
    return {s.rsplit(".", 1)[0] for s, _, _ in row.get("aretes", ())}


def writers_of(rows: list[dict]) -> dict[str, set[str]]:
    """{table: chaines ETL qui l'ecrivent}, `VUE` pour une vue."""
    found: dict[str, set[str]] = {}
    for r in rows:
        for table in writes(r):
            found.setdefault(table, set()).add(etl_chain(r["op"]))
    return found


def _inside(tables: set[str]) -> Callable[[str], bool]:
    """Arret de la remontee propre a une chaine ETL : hors de ses tables, ou en SDATRG/SDAINT."""
    return lambda node: is_end(node) or node.rsplit(".", 1)[0] not in tables


def _upstream_chains(
    tables: set[str], writers: dict[str, set[str]], views: dict[str, set[str]]
) -> set[str]:
    """Chaines ETL qui ecrivent ces tables, a travers les vues, qui ne sont d'aucune chaine."""
    found: set[str] = set()
    seen: set[str] = set()
    todo = list(tables)
    while todo:
        if (table := todo.pop()) in seen:
            continue
        seen.add(table)
        for name in writers.get(table, ()):
            if name == VIEW:
                todo += views.get(table, ())
            else:
                found.add(name)
    return found


def _pct(part: int, total: int) -> int:
    return round(100 * part / total) if total else 0


def _top(counter: Counter[str], n: int) -> str:
    return " ; ".join(f"{v} x {k}" for k, v in counter.most_common(n))


def etl_chains(
    rows: list[dict],
    states: States,
    graph: Upstream,
    writers: dict[str, set[str]],
    chain: dict[str, Chain],
    filtered: dict[str, Chain],
) -> list[dict]:
    """Une ligne par chaine ETL (les vues n'en sont d'aucune), sur les colonnes des tables
    qu'elle ecrit. `avec_origine` : source ou constante. `complete` : chaine propre, remontee
    jusqu'aux tables qu'elle lit sans les ecrire ; `bout_en_bout` : jusqu'en SDATRG/SDAINT,
    `coupee_par` dit dans quelles chaines ETL elle casse. `_filtres` : les colonnes qui
    choisissent les lignes comprises. `amont` : chaines ETL lues, a travers les vues ;
    `entrees_orphelines` : tables lues que rien n'ecrit, hors SDATRG/SDAINT."""
    ops: dict[str, list[dict]] = {}
    for r in rows:
        ops.setdefault(etl_chain(r["op"]), []).append(r)
    views = {t: reads(r) for r in ops.pop(VIEW, []) for t in writes(r)}
    report = []
    for name, own in sorted(ops.items()):
        tables = set[str]().union(*map(writes, own))
        cols = [(t, c) for t in sorted(tables) for c in states.get(t, {})]
        nodes = [f"{t}.{c}" for t, c in cols]
        kinds = [states[t][c][0] for t, c in cols]
        stop = _inside(tables)
        walk, walk_rows = walker(graph, states, stop=stop), walker(graph, states, True, stop)
        local = [walk(x)[0] for x in nodes]
        entries = set[str]().union(*map(reads, own)) - tables
        cut = Counter(owner(chain[x][0], writers) for x in nodes if chain[x][0])
        n = len(nodes)
        report.append(
            {
                "chaine": name,
                "operations": len(own),
                "non_analysees": sum(r["statut"].startswith(FAILED) for r in own),
                "tables": len(tables),
                "colonnes": n,
                "avec_origine": _pct(sum(k in ("source", CONSTANT) for k in kinds), n),
                "source_partielle": kinds.count("source_partielle"),
                "filtres_non_suivis": sum(
                    t.endswith(".*") for r in own for t, _, _ in r.get("ecrites_sans_source", ())
                ),
                "complete": _pct(local.count(""), n),
                "complete_filtres": _pct(sum(not walk_rows(x)[0] for x in nodes), n),
                "bout_en_bout": _pct(sum(not chain[x][0] for x in nodes), n),
                "bout_en_bout_filtres": _pct(sum(not filtered[x][0] for x in nodes), n),
                "ruptures_internes": _top(Counter(r for r in local if r), 3),
                "coupee_par": _top(cut, 5),
                "amont": " ".join(sorted(_upstream_chains(entries, writers, views) - {name})),
                "entrees_orphelines": " ".join(
                    sorted(t for t in entries if t not in writers and not is_end(t))
                ),
            }
        )
    return report


def write_etl_chains(report: list[dict]) -> None:
    with (OUT / "chaines_etl.csv").open("w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerows([list(report[0]), *(r.values() for r in report)] if report else [])


def etl_summary(report: list[dict]) -> str:
    worst = sorted(report, key=lambda r: -r["colonnes"] * (100 - r["bout_en_bout"]))
    lines = [f"Chaines ETL : {len(report)} (toutes : chaines_etl.csv). complete : jusqu'aux "
             "tables qu'elle lit sans les ecrire ; bout en bout : jusqu'en SDATRG/SDAINT ; "
             "(f) : filtres compris. Celles qui ont le plus de colonnes coupees de bout en bout :",
             f"  {'chaine':30}{'ops':>5}{'non anal.':>11}{'colonnes':>10}{'origine':>9}"
             f"{'complete':>10}{'(f)':>6}{'bout en bout':>14}{'(f)':>6}  coupee par"]  # fmt: skip
    for r in worst[:15]:
        lines.append(f"  {r['chaine']:30}{r['operations']:5}{r['non_analysees']:11}"
                     f"{r['colonnes']:10}{r['avec_origine']:8}%{r['complete']:9}%"
                     f"{r['complete_filtres']:5}%{r['bout_en_bout']:13}%"
                     f"{r['bout_en_bout_filtres']:5}%  {r['coupee_par']}")  # fmt: skip
    return "\n".join(lines)


def metrics(
    rows: list[dict], chain: dict[str, Chain], filtered: dict[str, Chain], gaps: list
) -> dict[str, float]:
    """Chiffres de tete d'un run, compares au run precedent."""
    dmd = [v for node, v in chain.items() if node.startswith("DMD")]
    dmd_rows = [v for node, v in filtered.items() if node.startswith("DMD")]

    def share(values: list[Chain], sure: bool = False) -> float:
        done = sum(1 for rupture, g in values if not rupture and not (sure and g))
        return round(100 * done / max(len(values), 1), 1)

    status = Counter(r["statut"].split(":")[0] for r in rows)
    return {
        "operations": len(rows),
        **{f"statut_{k}": v for k, v in sorted(status.items())},
        "colonnes": len(chain),
        "chaines_completes_pct": share(list(chain.values())),
        "chaines_completes_dmd_pct": share(dmd),
        "chaines_completes_sans_supposition_dmd_pct": share(dmd, sure=True),
        "chaines_completes_filtres_pct": share(list(filtered.values())),
        "chaines_completes_filtres_dmd_pct": share(dmd_rows),
        "ecarts_trac": len(gaps),
    }


def write_metrics(values: dict[str, float]) -> str:
    """metrics.json, et l'evolution depuis le run precedent."""
    path = OUT / "metrics.json"
    before = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    path.write_text(json.dumps(values, indent=1) + "\n", encoding="utf-8")
    if before is None:
        return "Evolution : premier run (metrics.json ecrit)."
    changed = [f"  {k} : {before.get(k, '-')} -> {v}" for k, v in values.items()
               if before.get(k) != v] or ["  aucune"]  # fmt: skip
    return "\n".join(["Evolution depuis le run precedent :", *changed])


type Gap = tuple[str, str, str, str, str]  # chaine, cible, ecart, table, detail


def trac_gaps(rows: list[dict], trac: dict[str, set[str]]) -> list[Gap]:
    """(chaine, cible, ecart, table, detail) entre les tables que lisent les operations d'une
    cible, toutes ensemble, et les sources que V_M_TRAC_DATA declare pour elle, STG comprises.
    `chaine` : les chaines ETL des operations de la cible (vide sans operation). Une cible sans
    ecart a une ligne `ok` : toutes les cibles y sont. Les vues n'y sont pas."""
    read: dict[str, set[str]] = {}
    chains: dict[str, set[str]] = {}
    failed: Counter[str] = Counter()
    for r in rows:
        if r["op"].startswith(f"{VIEW}.") or not r["cible"]:
            continue
        cible = base_name(r["cible"])
        tables = read.setdefault(cible, set())
        chains.setdefault(cible, set()).add(etl_chain(r["op"]))
        failed[cible] += r["statut"].startswith(FAILED)
        tables.update(reads(r))
    gaps: list[Gap] = []
    for cible, tables in sorted(read.items()):
        chain = " ".join(sorted(chains[cible]))
        if cible not in trac:
            gaps.append((chain, cible, "cible_absente_de_trac", "", ""))
            continue
        names = {base_name(t) for t in tables} - NOISE - {cible}
        declared = trac[cible]
        detail = f"{n} operation(s) de la cible non analysee(s)" if (n := failed[cible]) else ""
        gaps += [(chain, cible, "lue_non_declaree", t, "") for t in sorted(names - declared)]
        gaps += [(chain, cible, "declaree_non_lue", t, detail) for t in sorted(declared - names)]
        if names == declared:
            gaps.append((chain, cible, "ok", "", ""))
    gaps += [("", cible, "cible_sans_operation", "", "") for cible in sorted(trac.keys() - read)]
    return gaps


def trac_summary(gaps: list[Gap], trac: dict[str, set[str]]) -> str:
    kinds = Counter(kind for _, _, kind, *_ in gaps)
    lines = [f"Ecarts avec V_M_TRAC_DATA ({len(trac)} cibles declarees ; tous : trac_ecarts.csv)"]
    lines.append(f"  {'cible conforme (ok)':50} {kinds['ok']:6}")
    for kind, label in (
        ("lue_non_declaree", "table lue par le SQL, non declaree"),
        ("declaree_non_lue", "table declaree, lue par aucune operation analysee"),
        ("cible_absente_de_trac", "cible ecrite, absente de TRAC"),
        ("cible_sans_operation", "cible declaree, ecrite par aucune operation"),
    ):
        lines.append(f"  {label:50} {kinds[kind]:6}")
        lines += [
            f"    {c}{' <- ' + t if t else ''}{f'  ({d})' if d else ''}"
            for _, c, k, t, d in gaps
            if k == kind
        ][:10]
    return "\n".join(lines)


def write_trac_gaps(gaps: list[Gap]) -> None:
    with (OUT / "trac_ecarts.csv").open("w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerow(("chaine", "cible", "ecart", "table", "detail"))
        out.writerows(gaps)


def compare_dependencies(rows: list[dict], dependencies: set[tuple[str, str]]) -> str:
    """Tables lues par chaque vue analysee, selon le lignage et selon ALL_DEPENDENCIES : ce que
    le dictionnaire voit et que le parseur rate, et l'inverse."""
    ours = {
        r["cible"]: reads(r)
        for r in rows
        if r["op"].startswith(f"{VIEW}.") and r["statut"] in ("ok", "vide")
    }
    oracle: dict[str, set[str]] = {view: set() for view in ours}
    for view, table in dependencies:
        if view in oracle and table.rsplit(".", 1)[-1] not in NOISE:
            oracle[view].add(table)
    both = sum(len(ours[v] & oracle[v]) for v in ours)
    only_oracle = sorted(f"{v} <- {t}" for v in ours for t in oracle[v] - ours[v])
    only_ours = sorted(f"{v} <- {t}" for v in ours for t in ours[v] - oracle[v])
    agree = sum(ours[v] == oracle[v] for v in ours)
    lines = [
        f"Vues comparees a ALL_DEPENDENCIES (tables lues) : {len(ours)}, "
        f"dont {agree} en accord complet",
        f"  tables lues selon les deux               {both:7}",
        f"  selon ALL_DEPENDENCIES seulement         {len(only_oracle):7}  (ratees par le lignage)",
        f"  selon le lignage seulement               {len(only_ours):7}  "
        "(db link, schema mal resolu, ou dictionnaire incomplet)",
    ]
    lines += [f"    dictionnaire seul : {x}" for x in only_oracle[:10]]
    lines += [f"    lignage seul : {x}" for x in only_ours[:10]]
    return "\n".join(lines)


def view_dependencies() -> set[tuple[str, str]]:
    """(SCHEMA.VUE, SCHEMA.TABLE lue) selon ALL_DEPENDENCIES."""
    _, rows = client.fetch(VIEW_DEPENDENCIES, max_rows=ALL, max_seconds=LOAD_SECONDS)
    return {(view, table) for view, table in rows}


def declared_sources() -> dict[str, set[str]]:
    """{cible: {sources}} declarees dans V_M_TRAC_DATA."""
    sql = TRAC_DATA_ALL.format(
        source=framework.select(framework.TRAC_DATA, "target_name, source_name")
    )
    trac: dict[str, set[str]] = {}
    for target, source in client.fetch(sql, max_rows=ALL, max_seconds=LOAD_SECONDS)[1]:
        trac.setdefault(target.upper(), set()).add(source.upper())
    return trac


def dump_failures(rows: list[dict], ops: list[tuple]) -> int:
    """Un fichier SQL par mode d'echec distinct, dans failures/ : de quoi corriger le parseur
    sans repasser par la base. Le nom du fichier porte le nombre d'operations concernees."""
    out = OUT / "failures"
    for old in out.glob("*.sql"):
        old.unlink()
    out.mkdir(parents=True, exist_ok=True)
    sql_of = {op_id(op): (op[5] or "") for op in ops}
    broken = [r for r in rows if r["statut"] in ("erreur", "timeout")]
    modes = Counter(r.get("message", r["statut"]) for r in broken)
    for rank, (mode, count) in enumerate(modes.most_common(12), 1):
        row = next(r for r in broken if r.get("message", r["statut"]) == mode)
        slug = re.sub(r"\W+", "_", mode.lower())[:60].strip("_")  # NOSONAR
        header = (
            f"-- {count} operation(s) : {mode}\n-- premiere : {row['op']}"
            f" (cible {row.get('cible')}, {row.get('lignes')} lignes)\n"
            f"-- formes non reconnues : {row.get('templates') or 'aucune'}\n"
            f"-- contexte : {row.get('contexte') or '-'}\n\n"
        )
        (out / f"{rank:02d}_{count:04d}_{slug}.sql").write_text(
            header + sql_of.get(row["op"], ""), encoding="utf-8"
        )
    return len(modes)


def write_sample(ops: list[tuple], rows: list[dict], trac: dict[str, set[str]]) -> int:
    """Pour `n` operations analysees sans erreur : les aretes colonne calculees en face des
    sources declarees dans TRAC_DATA. Sert a verifier que le lignage est JUSTE, pas seulement
    present : la couverture ne mesure que le second."""
    out = OUT / "sample"
    for old in out.glob("*.md"):
        old.unlink()
    out.mkdir(parents=True, exist_ok=True)
    sql_of = {op_id(op): (op[5] or "", op[4]) for op in ops}
    good = [r for r in rows if r["statut"] == "ok"][:: max(1, len(rows) // SAMPLES)][:SAMPLES]
    for row in good:
        sql, cible = sql_of.get(row["op"], ("", None))
        target = target_of(cible) or None
        declared = sorted(trac.get(base_name(cible or ""), ()))
        edges = row["aretes"] + [[e, t, k] for t, k, e in row["ecrites_sans_source"]]
        lines = [
            f"# {row['op']} -> {target}",
            "",
            f"Sources declarees (V_M_TRAC_DATA) : {', '.join(declared) or 'aucune'}",
            f"Suppositions : {describe(_guesses(row, *row['suppositions'])) or 'aucune'}",
            f"Couverture : {row['exactes']}/{row['colonnes']} colonnes avec source",
            "",
            "## Aretes colonne calculees",
            *(f"- `{s}` -> `{t}` ({k})" for s, t, k in sorted(edges, key=lambda e: e[1])),
            "",
            "## SQL",
            "```sql",
            sql.strip(),
            "```",
        ]
        (out / f"{row['op']}.md").write_text("\n".join(lines), encoding="utf-8")
    return len(good)


def main() -> None:
    ops, columns = build.load([], None)
    OUT.mkdir(parents=True, exist_ok=True)
    before = preflight(ops, columns)
    (OUT / "preflight.txt").write_text(before + "\n", encoding="utf-8")
    print(before)
    if not REPORT.exists():
        raise SystemExit(f"\n{REPORT} absent : lancer d'abord vivia-lineage-build.")
    build.init(columns)
    trac = declared_sources()
    rows = [measure(json.loads(x)) for x in REPORT.read_text(encoding="utf-8").splitlines()]
    states = column_states(rows, columns)
    graph = upstream(rows)
    chain, filtered = chains(graph, states), chains(graph, states, filters=True)
    writers = writers_of(rows)
    write_columns(states, chain, filtered)
    report = etl_chains(rows, states, graph, writers, chain, filtered)
    write_etl_chains(report)
    gaps = trac_gaps(rows, trac)
    write_trac_gaps(gaps)
    summary = "\n\n".join([
        summarize(rows),
        table_summary(states),
        chain_summary(chain, filtered, writers),
        etl_summary(report),
        trac_summary(gaps, trac),
        compare_dependencies(rows, view_dependencies()),
        write_metrics(metrics(rows, chain, filtered, gaps)),
    ])  # fmt: skip
    modes = dump_failures(rows, ops)
    sampled = write_sample(ops, rows, trac)
    summary += (
        f"\n\nGraphe utilise par les outils : {GRAPH}."
        f"\n{modes} mode(s) d'echec distinct(s) dans {OUT / 'failures'} (un .sql chacun)."
        f"\n{sampled} operation(s) a relire dans {OUT / 'sample'}."
    )
    (OUT / "summary.txt").write_text(summary + "\n", encoding="utf-8")
    print(summary)
