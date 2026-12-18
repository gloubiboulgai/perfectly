"""Graphe colonne de toutes les operations ELT et de toutes les vues (lecture seule).

Chaque operation de V_M_OPERATION_ALL, et chaque vue des schemas zone + type lue comme
`CREATE VIEW <vue> AS <texte>`, est analysee avec le dictionnaire ALL_TAB_COLUMNS (qui
developpe les `*`). Une ligne JSON par operation dans `REPORT`, ecrite au fil de l'eau
(`--resume` reprend) ; un run complet ecrit le graphe `GRAPH`, lu par trace_column et
find_impacts. Un run partiel (des chaines, `VUE` pour les vues, ou `-n`) refait ses operations
dans `REPORT` sans toucher aux autres, et laisse `GRAPH`. La couverture se lit ensuite avec
`vivia-lineage-coverage`.
"""

import argparse
import csv
import json
import re
import signal
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Never

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.schema import ensure_schema

from vivia.lineage import TABLE, default_table, lineage
from vivia.lineage.graph import ANY, FILTERS, GRAPH, VIEW, Edge
from vivia.oracle import client, framework
from vivia.oracle.framework import VARIANT_SUFFIX, base_name, mask_templates, strip_noise

REPORT = Path("artifacts/lineage/report.jsonl")
ALL = 10_000_000
LOAD_SECONDS = 600
TIMEOUT = 60  # secondes par operation

# SQL propre a ce script (il ne partage rien avec les outils du MCP explore). La cible est
# qualifiee par TARGET_SCHEMA quand c'est un vrai schema, pas un gabarit (`#schema#`).
OPERATIONS = (
    "SELECT chain_name, flow_name, operation_nr, operation_description, "
    "CASE WHEN INSTR(target_schema, '#') = 0 THEN target_schema || '.' END || target_table, "
    "operation FROM ({source}) WHERE validity_end_date > SYSDATE AND {where} "
    "ORDER BY chain_name, flow_name, operation_nr"
)
# Dictionnaire des schemas zone + type, colonnes dans l'ordre de la table (COLUMN_ID).
DICTIONARY_COLUMNS = (
    "SELECT owner, table_name, column_name, data_type FROM all_tab_columns "
    f"WHERE REGEXP_LIKE(owner, '{framework.DATA_SCHEMAS}') "
    "ORDER BY owner, table_name, column_id"
)
# Vues : leur texte est lu comme une operation `CREATE VIEW <vue> AS <texte>` (TEXT est un LONG).
VIEWS = (
    "SELECT owner, view_name, text FROM all_views "
    f"WHERE REGEXP_LIKE(owner, '{framework.DATA_SCHEMAS}')"
)
# SQL qu'on ne sait pas analyser : a signaler, jamais a ignorer en silence.
UNSUPPORTED = {
    "plsql": re.compile(
        r"^\s*(<<\s*\w+\s*>>\s*)?(BEGIN|DECLARE)\b|EXECUTE\s+IMMEDIATE",  # NOSONAR
        re.I | re.M,
    ),
    "with_function": re.compile(r"\bWITH\s+(FUNCTION|PROCEDURE)\b", re.I),  # NOSONAR
    "insert_all": re.compile(r"^\s*INSERT\s+(ALL|FIRST)\b", re.I),  # NOSONAR
}
# Chaines et commentaires : un BEGIN ou un INSERT ALL qui s'y trouve n'est pas du code.
NOT_CODE = re.compile(r"'(?:[^']|'')*'|--[^\n]*|/\*.*?\*/", re.S)  # NOSONAR


def unsupported_kind(sql: str) -> str | None:
    """Premiere forme que le parseur ne sait pas lire (PL/SQL, INSERT ALL...), ou None. Le test
    se fait hors commentaires et chaines : un bloc `-- charge` puis `BEGIN ... END;` est du
    PL/SQL, et un `begin` dans un commentaire n'en est pas."""
    code = NOT_CODE.sub(lambda m: " " * len(m[0]) if m[0][0] != "'" else "''", sql)
    return next((k for k, rx in UNSUPPORTED.items() if rx.search(code)), None)


# Etat d'un process d'analyse : dictionnaire au format sqlglot, et {table: [schemas]}.
state: dict = {}


class Timeout(Exception):
    pass


@contextmanager
def time_limit(seconds: float) -> Iterator[None]:
    """Interrompt l'analyse au bout de `seconds` (Unix ; sans delai ailleurs)."""
    if not hasattr(signal, "setitimer"):
        yield
        return

    def stop(*_: object) -> Never:
        raise Timeout

    previous = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def owners_index(columns: dict) -> dict[str, list[str]]:
    """{table: [schemas qui la portent]}, pour resoudre une cible donnee sans schema."""
    owners: dict[str, list[str]] = {}
    for owner, tables in columns.items():
        for table in tables:
            owners.setdefault(table, []).append(owner)
    return owners


def init(columns: dict) -> None:
    """Etat d'un process : dictionnaire {schema: {table: {colonne: type}}}."""
    sys.setrecursionlimit(5000)  # les CTE tres imbriquees depassent la limite par defaut
    state.update(schema=ensure_schema(columns, dialect="oracle"), owners=owners_index(columns))


def resolve_target(cible: str | None) -> tuple[str, list[str]]:
    """SCHEMA.TABLE de la cible : tel quel si qualifie, sinon avec `default_table` (et ses
    candidats si c'est une supposition). Vide si l'operation n'a pas de table cible."""
    name = strip_noise((cible or "").strip().upper())
    if not name or "." in name:
        return name, []
    found, candidates = default_table(name, state["schema"], source=False)
    return (".".join(found), candidates) if found else (name, [])


def target_of(cible: str | None) -> str:
    return resolve_target(cible)[0]


def home_of(op: tuple, target: str) -> str:
    """Schema ou s'execute le SQL : celui de la vue ; pour une operation, le `*INT` de la zone de
    sa cible (une operation de DMDINT.V_M_OPERATION ecrit en DMD et s'execute dans DMDINT)."""
    schema = target.split(".")[0] if "." in target else ""
    return schema if op[0] == VIEW else schema[:3] + "INT" if schema else ""


def qualify_node(node: str) -> str:
    """`T.COL` ou `#SCH#.T.COL` -> `SCHEMA.T.COL` quand le dictionnaire connait la table : un meme
    noeud porte le meme nom dans toutes les operations, et le graphe se raccorde. Un schema ecrit
    reste, meme absent du dictionnaire (pas de droit) : SDETRG.T n'est pas SDESTG.T."""
    *path, column = node.split(".")
    if len(path) == 2 and not path[0].startswith("#"):
        return node
    table = target_of(path[-1]) if path else ""
    return f"{table}.{column}" if "." in table else node


def same_table(table: str) -> str:
    """SCHEMA.T$C, T$V ou T$CV -> SCHEMA.T quand le dictionnaire porte aussi SCHEMA.T : une
    variante d'une table est cette table (SDATRG.T et SDATRG.T$V, un seul noeud). Pas dans un
    *INT, dont les vues d'interface sont repliees par `fold_views`. Etat `init` requis."""
    schema, _, name = table.rpartition(".")
    base = re.sub(VARIANT_SUFFIX, "", name)  # NOSONAR
    if base == name or schema.endswith("INT") or schema not in state["owners"].get(base, ()):
        return table
    return f"{schema}.{base}"


def same_tables(row: dict) -> dict:
    """La ligne du rapport, chaque variante de table sous le nom de sa table (`same_table`). Un
    lien que cela ramene dans sa propre table (T -> T$V, la variante chargee depuis sa table)
    disparait : ce n'est pas une boucle T lit T. Sur une ligne deja traitee, ne change rien."""

    def same(node: str) -> str:
        table, _, column = node.rpartition(".")
        return f"{same_table(table)}.{column}"

    edges = {
        (same(s), same(t), kind): None
        for s, t, kind in row.get("aretes", ())
        if _table(s) == _table(t) or _table(same(s)) != _table(same(t))
    }
    unsourced = {
        (same(t), kind, expr): None for t, kind, expr in row.get("ecrites_sans_source", ())
    }
    names = {
        "aretes": [list(a) for a in edges],
        "ecrites_sans_source": [list(u) for u in unsourced],
        "par_position": sorted({same(n) for n in row.get("par_position", ())}),
    }
    return row | {k: v for k, v in names.items() if k in row}


def short_error(err: Exception) -> str:
    """Nom et description de l'erreur, sans coordonnees ni repr de token : regroupable."""
    errors = getattr(err, "errors", None)
    text = errors[0]["description"] if errors else str(err)
    text = re.sub(r"<Token token_type: TokenType\.(\w+).*?>", r"<\1>", text)  # NOSONAR
    return f"{type(err).__name__}: {' '.join(text.split())}"[:160]


def odd_templates(sql: str) -> list[str]:
    """Formes que le masquage ne reconnait pas : `#` hors `#MOT#`/`NUM#`, et les variables de
    substitution `&var` / `&&var` (elles cassent le parsing sans etre des templates)."""
    text = NOT_CODE.sub(" ", mask_templates(sql))
    found = re.finditer(r"(?<![\w$])#[^\s,;()=]{0,30}|&{1,2}\w+", text)  # NOSONAR
    return sorted({m[0].lower() for m in found})[:5]


def error_context(err: Exception) -> str | None:
    """SQL autour de l'erreur d'analyse, sur une ligne, l'endroit fautif entre « »."""
    errors = getattr(err, "errors", None)
    if not errors:
        return None
    e = errors[0]

    def clean(text: str) -> str:  # SQL d'origine (TPL#x# -> #x#), caracteres non ASCII visibles
        return ascii(" ".join(text.replace("TPL#", "#").split()))[1:-1]

    return (
        f"{clean(e['start_context'][-70:])}«{clean(e['highlight'])}»{clean(e['end_context'][:40])}"
    )


def op_id(op: tuple) -> str:
    return f"{op[0]}.{op[1]}.{op[2]}"


def analyze(op: tuple) -> dict:
    """Une operation -> une ligne de rapport. Ne leve jamais : tout echec devient un statut."""
    try:
        return _analyze(op)
    except Exception as err:
        return {"op": op_id(op), "cible": op[4], "statut": "erreur", "message": short_error(err)}


def _analyze(op: tuple) -> dict:
    cible, sql = op[4], op[5] or ""
    out = {"op": op_id(op), "cible": cible, "lignes": sql.count("\n") + 1, "aretes": [],
           "ecrites_sans_source": [], "suppositions": {}}  # fmt: skip
    if kind := unsupported_kind(sql):
        return out | {"statut": f"non_analysable:{kind}"}
    out["templates"] = odd_templates(sql)
    target, candidates = resolve_target(cible)  # sans cible : seuls INSERT/MERGE nomment la leur
    start = time.perf_counter()
    try:
        with time_limit(TIMEOUT):
            edges = lineage(
                sql, columns=True, schema=state["schema"], target=target or None,
                home=home_of(op, target),
            )  # fmt: skip
    except Timeout:
        return out | {"statut": "timeout", "secondes": TIMEOUT}
    except Exception as err:
        return out | {
            "statut": "erreur",
            "message": short_error(err),
            "contexte": error_context(err),
            "secondes": _since(start),
        }
    # Le graphe ; a part, les colonnes ecrites sans source (constante, expression non suivie).
    aretes = {
        (qualify_node(e["source"]), qualify_node(e["target"]), e["kind"]): None
        for e in edges
        if e["kind"] in ANY
    }
    unsourced = {(qualify_node(e["target"]), e["kind"], e["source"]): None for e in edges}
    # Tables supposees (cible comprise) -> candidats, la retenue en premier.
    guesses = {target: candidates} if candidates else {}
    for e in edges:
        guesses |= e.get("suppose", {})
    return out | {
        "aretes": [list(a) for a in aretes],
        "ecrites_sans_source": [list(u) for u in unsourced if u[1] not in ANY],
        "suppositions": guesses,
        "par_position": sorted({qualify_node(e["target"]) for e in edges if e.get("par_position")}),
        "statut": "ok" if edges else ("vide" if target else "sans_cible"),
        "secondes": _since(start),
    }


def _since(start: float) -> float:
    return round(time.perf_counter() - start, 2)


def write_graph(rows: list[dict], ops: list[tuple]) -> int:
    """Ecrit le graphe colonne de toutes les operations, vues d'interface repliees sur leur table
    (`fold_views`) : fichier remplace d'un coup, le MCP peut le lire pendant l'ecriture."""
    by_id = {op_id(op): op for op in ops}
    edges = fold_views([
        Edge(*a[:2], *by_id[r["op"]][:3], *a[2:])
        for r in rows
        if r["op"] in by_id
        for a in r.get("aretes", ())
    ])  # fmt: skip
    tmp = GRAPH.with_suffix(".tmp")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    with tmp.open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([Edge._fields, *edges])
    tmp.replace(GRAPH)
    return len(edges)


def fold_views(edges: list[Edge]) -> list[Edge]:
    """Replie chaque vue d'interface sur la table qu'elle expose : SDEINT.V_T$C, dont le texte lit
    SDETRG.T (meme nom commun, `base_name`), quitte le graphe, et ce qui la lit lit ce qu'elle
    lit. Une colonne n'a ainsi qu'un noeud, que le code lise la table ou une de ses vues, et les
    outils comme l'app n'ont rien a masquer. Les filtres de la vue passent a ses lecteurs
    (`_through`) ; une vue que rien ne lit disparait avec ses liens. Les autres vues restent."""
    own: dict[str, dict[str, list[Edge]]] = defaultdict(lambda: defaultdict(list))
    read: dict[str, set[str]] = defaultdict(set)  # noms communs des tables lues par chaque vue
    for e in edges:
        if e.chain == VIEW:
            own[_table(e.target)][e.target].append(e)
            read[_table(e.target)].add(base_name(_table(e.source)))
    folded = {
        view
        for view, names in read.items()
        if base_name(view) != view.rpartition(".")[2] and base_name(view) in names
    }

    def through(e: Edge, path: frozenset[str] = frozenset()) -> list[Edge]:
        """`e`, lue a la source : a travers les vues repliees, jusqu'aux tables. `path` : les vues
        deja traversees ; une vue qui se relit par une autre (V_T lit V_T$C qui lit V_T) arrete
        cette branche, qui n'apporte rien de plus."""
        view, _, column = e.source.rpartition(".")
        if view not in folded:
            return [e]
        if view in path:
            return []
        hops = own[view]
        found = (
            [h for written in hops.values() for h in written]
            if column == "*"
            else hops.get(e.source, []) + hops.get(f"{view}.*", [])
        )
        return [x for h in found for x in through(_through(h, e), path | {view})]

    kept = (e for e in edges if not (e.chain == VIEW and _table(e.target) in folded))
    return list(dict.fromkeys(x for e in kept for x in through(e)))


def _through(hop: Edge, reader: Edge) -> Edge:
    """`reader`, qui lit une colonne de vue, lu a la source de `hop`, une arete du texte de cette
    vue : il garde son operation. Un filtre de la vue reste un filtre : sur la cible du lecteur,
    ou sur toute sa table quand il choisit les lignes de la vue et que le lecteur recopie une
    valeur. Un lien `table` le reste, depuis toute la table source."""
    if hop.kind in FILTERS:
        rows = hop.target.endswith(".*") and reader.kind not in FILTERS
        target = f"{_table(reader.target)}.*" if rows else reader.target
        return reader._replace(source=hop.source, target=target, kind=hop.kind)
    if TABLE in (hop.kind, reader.kind) and reader.kind not in FILTERS:
        return reader._replace(source=f"{_table(hop.source)}.*", kind=TABLE)
    return reader._replace(source=hop.source)


def _table(node: str) -> str:
    return node.rpartition(".")[0]


def add_hidden_tables(columns: dict, views: list[tuple[str, str, str]]) -> list[str]:
    """Ajoute au dictionnaire les tables que lit une vue d'interface, mais que le compte ne voit
    pas (pas de droit SELECT), avec les colonnes de la vue : SDEINT.V_T$C lit SDETRG.T, absente
    de ALL_TAB_COLUMNS -> SDETRG.T. Sans elles, le lignage lirait la vue a la place de la table
    et ne relierait plus l'operation qui charge SDETRG.T a celles qui la lisent. La vue sans
    suffixe d'abord : elle expose toute la table. Renvoie les tables ajoutees."""
    added = []
    for owner, view, text in sorted(views, key=lambda v: v[1].endswith(framework.VIEW_VARIANTS)):
        name = base_name(f"{owner}.{view}")
        if name == view or view not in columns.get(owner, {}):
            continue
        try:
            tables = list(sqlglot.parse_one(strip_noise(text), read="oracle").find_all(exp.Table))
        except SqlglotError:  # la vue est analysee plus loin : son echec y sera signale
            continue
        for t in tables:
            db = t.db.upper()
            if db and t.name.upper() == name and name not in columns.get(db, {}):
                columns.setdefault(db, {})[name] = dict(columns[owner][view])
                added.append(f"{db}.{name}")
    return added


def _names(row: dict) -> set[str]:
    """Noms (sans schema) des tables qu'une ligne du rapport lit ou ecrit."""
    nodes = [n for a in row.get("aretes", ()) for n in a[:2]]
    nodes += [u[0] for u in row.get("ecrites_sans_source", ())]
    return {n.rsplit(".", 1)[0].rsplit(".", 1)[-1] for n in nodes}


def written_tables(rows: list[dict], ops: list[tuple], columns: dict) -> dict:
    """Tables lues par un `*` non developpe (absentes du dictionnaire : table de travail creee
    par un flux...) qu'une operation analysee ecrit : {schema: {table: {colonne: type}}}, avec
    les colonnes que les operations y ecrivent. Une table ecrite sans schema est dans celui ou
    s'execute son operation (`home_of`). Etat `init` requis."""
    # shortcut: colonnes reunies sur tous les flux ; une table de travail recreee avec d'autres
    # colonnes d'un flux a l'autre developpe trop large. Passer par flux si cela se voit.
    stars = {
        s[:-2].rsplit(".", 1)[-1] for r in rows for s, _, k in r.get("aretes", ()) if k == TABLE
    }
    by_id = {op_id(o): o for o in ops}
    found: dict = {}
    for r in rows:
        targets = [a[1] for a in r.get("aretes", ())] + [
            u[0] for u in r.get("ecrites_sans_source", ())
        ]
        for node in targets:
            table, column = node.rsplit(".", 1)
            schema, _, name = table.rpartition(".")
            if column == "*" or name not in stars or r["op"] not in by_id:
                continue
            schema = schema or home_of(by_id[r["op"]], target_of(r["cible"]))
            if schema and name not in columns.get(schema, {}):
                found.setdefault(schema, {}).setdefault(name, {})[column] = "UNKNOWN"
    return found


def expand_stars(rows: list[dict], ops: list[tuple], columns: dict, workers: int) -> list[dict]:
    """Seconde passe : les tables de `written_tables` entrent au dictionnaire, et les operations
    qui les lisent ou les ecrivent sont refaites (meme nom de noeud des deux cotes). Jusqu'a ce
    qu'aucune ne s'ajoute : un `*` developpe peut remplir une autre table de travail."""
    init(columns)
    while added := written_tables(rows, ops, columns):
        columns = {o: {**columns.get(o, {}), **added.get(o, {})} for o in columns | added}
        names = {t for tables in added.values() for t in tables}
        redo = {r["op"] for r in rows if names & _names(r)}
        print(f"{len(names)} table(s) lue(s) par un * et ecrite(s) par le corpus : "
              f"{len(redo)} operation(s) refaite(s)")  # fmt: skip
        jobs = [o for o in ops if op_id(o) in redo]
        with ProcessPoolExecutor(workers, initializer=init, initargs=(columns,)) as pool:
            again = {r["op"]: r for r in pool.map(analyze, jobs, chunksize=1)}
        rows = [again.get(r["op"], r) for r in rows]
        init(columns)
    return rows


def load(chaines: list[str], limit: int | None) -> tuple[list[tuple], dict]:
    """Operations des `chaines` (toutes si vide), les vues comprises si `VUE` en est, et
    dictionnaire {schema: {table: {colonne: type}}}, lus en base. Toutes les vues completent le
    dictionnaire (`add_hidden_tables`), meme pour un run partiel : une operation donne le meme
    lignage dans les deux."""
    params = {f"chaine_{i}": c.strip().upper() for i, c in enumerate(chaines)}
    where = f"chain_name IN ({', '.join(':' + n for n in params)})" if chaines else "1 = 1"
    sql = OPERATIONS.format(source=framework.operations(), where=where)
    _, ops = client.fetch(sql, params, max_rows=limit or ALL, max_seconds=LOAD_SECONDS)
    columns: dict = {}
    _, rows = client.fetch(DICTIONARY_COLUMNS, max_rows=ALL, max_seconds=LOAD_SECONDS)
    for owner, table, column, data_type in rows:
        columns.setdefault(owner, {}).setdefault(table, {})[column] = data_type
    _, views = client.fetch(VIEWS, max_rows=ALL, max_seconds=LOAD_SECONDS)
    hidden = add_hidden_tables(columns, views)
    print(f"{len(hidden)} table(s) sans droit, colonnes lues sur leur vue d'interface")
    views = [v for v in views if not chaines or VIEW in params.values()][: limit or ALL]
    ops += [(VIEW, f"{o}.{v}", 0, None, f"{o}.{v}", text) for o, v, text in views]
    return ops, columns


def main() -> None:
    parser = argparse.ArgumentParser(prog="vivia-lineage-build", description=__doc__)
    parser.add_argument(
        "chaines", nargs="*", help=f"seulement les operations de ces chaines ({VIEW} : les vues)"
    )
    parser.add_argument("-n", type=int, help="nombre maximal d'operations")
    parser.add_argument("-j", type=int, default=4, help="processus en parallele")
    parser.add_argument(
        "--resume", action="store_true", help="reprend REPORT : refait seulement les erreurs"
    )
    args = parser.parse_args()

    ops, columns = load(args.chaines, args.n)
    print(f"{len(ops)} operations, {sum(map(len, columns.values()))} tables au dictionnaire")
    partial = bool(args.chaines or args.n)
    kept = (
        [json.loads(x) for x in REPORT.read_text(encoding="utf-8").splitlines()]
        if (args.resume or partial) and REPORT.exists()
        else []
    )
    # Un run partiel refait ses operations et garde les autres lignes : le rapport reste entier
    # pour vivia-lineage-coverage. --resume garde aussi les siennes, sauf les erreurs (le code
    # change) et les lignes d'un format plus ancien.
    ids = {op_id(op) for op in ops}
    rows = [
        r
        for r in kept
        if (partial and r["op"] not in ids)
        or (args.resume and r["statut"] != "erreur" and "suppositions" in r)
    ]
    done = {r["op"] for r in rows}
    jobs = [op for op in ops if op_id(op) not in done]
    print(f"{len(jobs)} a analyser, {len(done)} deja faites", file=sys.stderr)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    pool = ProcessPoolExecutor(args.j, initializer=init, initargs=(columns,))
    with REPORT.open("w", encoding="utf-8") as out, pool:
        for row in rows:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
        for i, row in enumerate(pool.map(analyze, jobs, chunksize=1), 1):
            rows.append(row)
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()  # rien n'est perdu si le script s'arrete : --resume reprend
            if i % 100 == 0:
                print(f"  {i}/{len(jobs)}", file=sys.stderr)
    rows = [same_tables(r) for r in expand_stars(rows, ops, columns, args.j)]
    REPORT.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    status = Counter(r["statut"].split(":")[0] for r in rows)
    print(", ".join(f"{k} {v}" for k, v in status.most_common()) + f" ; rapport : {REPORT}")
    if not partial:  # un run partiel n'ecrase pas le graphe complet
        print(f"Graphe : {write_graph(rows, ops)} liens dans {GRAPH}.")
