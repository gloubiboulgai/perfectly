"""Couverture du lignage colonne sur toutes les operations ELT (lecture seule).

Pour chaque operation de V_M_OPERATION et chaque vue des schemas zone + type : analyse avec le
dictionnaire ALL_TAB_COLUMNS (qui developpe les `*`), temps, colonnes cibles rattachees a une
source, tables hors dictionnaire, ecart avec V_M_TRAC_DATA. Une ligne JSON par operation dans
artifacts/lineage_coverage/, puis un resume. Un run complet ecrit aussi le graphe colonne
(`vivia.lineage.graph.GRAPH`) lu par les outils trace_column et find_impacts.
"""

import argparse
import csv
import json
import re
import signal
import statistics
import sys
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Never

from sqlglot import exp
from sqlglot.schema import ensure_schema

from vivia.lineage import (
    FILTER,
    TABLE,
    VALUE,
    default_table,
    lineage,
    mask_templates,
    prepare,
    strip_noise,
)
from vivia.lineage.graph import GRAPH, VIEW, Edge
from vivia.oracle import client, framework
from vivia.oracle.framework import trac_name

OUT = Path("artifacts/lineage_coverage")
ALL = 10_000_000
LOAD_SECONDS = 600
TIMEOUT = 60  # secondes par operation
SAMPLES = 10  # operations exportees dans sample/

# SQL propre a ce script (il ne partage rien avec les outils du MCP explore).
OPERATIONS = (
    "SELECT chain_name, flow_name, operation_nr, operation_description, target_table, operation "
    "FROM ({source}) WHERE validity_end_date > SYSDATE AND {where} "
    "ORDER BY chain_name, flow_name, operation_nr"
)
# Dictionnaire des schemas zone + type, colonnes dans l'ordre de la table (COLUMN_ID).
DICTIONARY_COLUMNS = (
    "SELECT owner, table_name, column_name, data_type FROM all_tab_columns "
    "WHERE REGEXP_LIKE(owner, '^(SDA|SDE|DMD)(STG|TRG|INT)$') "
    "ORDER BY owner, table_name, column_id"
)
# Vues : leur texte est lu comme une operation `CREATE VIEW <vue> AS <texte>` (TEXT est un LONG).
VIEWS = (
    "SELECT owner, view_name, text FROM all_views "
    "WHERE REGEXP_LIKE(owner, '^(SDA|SDE|DMD)(STG|TRG|INT)$') AND {where}"
)
# Tables lues par les vues selon Oracle (niveau table), synonymes resolus vers leur table.
VIEW_DEPENDENCIES = (
    "SELECT d.owner || '.' || d.name, "
    "NVL(s.table_owner, d.referenced_owner) || '.' || NVL(s.table_name, d.referenced_name) "
    "FROM all_dependencies d LEFT JOIN all_synonyms s ON d.referenced_type = 'SYNONYM' "
    "AND s.owner = d.referenced_owner AND s.synonym_name = d.referenced_name "
    "WHERE d.type = 'VIEW' AND REGEXP_LIKE(d.owner, '^(SDA|SDE|DMD)(STG|TRG|INT)$') "
    "AND d.referenced_type IN ('TABLE', 'VIEW', 'MATERIALIZED VIEW', 'SYNONYM')"
)
# Toutes les sources declarees, par cible.
TRAC_DATA_ALL = (
    "SELECT DISTINCT target_name, source_name FROM ({source}) WHERE validity_end_date > SYSDATE"
)
# SQL qu'on ne sait pas analyser : a signaler, jamais a ignorer en silence.
UNSUPPORTED = {
    "plsql": re.compile(
        r"^\s*(<<\s*\w+\s*>>\s*)?(BEGIN|DECLARE)\b|EXECUTE\s+IMMEDIATE", re.I | re.M
    ),
    "with_function": re.compile(r"\bWITH\s+(FUNCTION|PROCEDURE)\b", re.I),
    "insert_all": re.compile(r"^\s*INSERT\s+(ALL|FIRST)\b", re.I),
}
# Chaines et commentaires : un BEGIN ou un INSERT ALL qui s'y trouve n'est pas du code.
_NOT_CODE = re.compile(r"'(?:[^']|'')*'|--[^\n]*|/\*.*?\*/", re.S)


def unsupported_kind(sql: str) -> str | None:
    """Premiere forme que le parseur ne sait pas lire (PL/SQL, INSERT ALL...), ou None. Le test
    se fait hors commentaires et chaines : un bloc `-- charge` puis `BEGIN ... END;` est du
    PL/SQL, et un `begin` dans un commentaire n'en est pas."""
    code = _NOT_CODE.sub(lambda m: " " * len(m[0]) if m[0][0] != "'" else "''", sql)
    return next((k for k, rx in UNSUPPORTED.items() if rx.search(code)), None)


NOISE = {"DUAL", "ROWNUM", "LEVEL", "ROWID", "SYSDATE"}  # lus par le SQL, jamais dans TRAC_DATA
_state: dict = {}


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


def init(columns: dict, trac: dict[str, set[str]]) -> None:
    """Etat d'un process : dictionnaire {schema: {table: {colonne: type}}} et TRAC_DATA."""
    sys.setrecursionlimit(5000)  # les CTE tres imbriquees depassent la limite par defaut
    _state.update(
        schema=ensure_schema(columns, dialect="oracle"),
        owners=owners_index(columns),
        trac=trac,
    )


def target_of(cible: str | None) -> str:
    """SCHEMA.TABLE de la cible : tel quel si qualifie, sinon avec `default_table`. Vide si
    l'operation n'a pas de table cible."""
    name = strip_noise((cible or "").strip().upper())
    if not name or "." in name:
        return name
    found = default_table(name, _state["schema"], source=False)
    return ".".join(found) if found else name


def qualify_node(node: str) -> str:
    """`T.COL` ou `#SCH#.T.COL` -> `SCHEMA.T.COL` quand le dictionnaire connait la table : un meme
    noeud porte le meme nom dans toutes les operations, et le graphe se raccorde."""
    *path, column = node.split(".")
    if len(path) == 2 and path[0] in _state["owners"].get(path[1], ()):
        return node
    table = target_of(path[-1]) if path else ""
    return f"{table}.{column}" if "." in table else node


def short_error(err: Exception) -> str:
    """Nom et description de l'erreur, sans coordonnees ni repr de token : regroupable."""
    errors = getattr(err, "errors", None)
    text = errors[0]["description"] if errors else str(err)
    text = re.sub(r"<Token token_type: TokenType\.(\w+).*?>", r"<\1>", text)
    return f"{type(err).__name__}: {' '.join(text.split())}"[:160]


def odd_templates(sql: str) -> list[str]:
    """Formes que le masquage ne reconnait pas : `#` hors `#MOT#`/`NUM#`, et les variables de
    substitution `&var` / `&&var` (elles cassent le parsing sans etre des templates)."""
    text = re.sub(r"'(?:[^']|'')*'|--[^\n]*|/\*.*?\*/", " ", mask_templates(sql), flags=re.S)
    found = re.finditer(r"(?<![\w$])#[^\s,;()=]{0,30}|&{1,2}\w+", text)
    return sorted({m[0].lower() for m in found})[:5]


def statement_kind(sql: str) -> str:
    """`plsql`... si non analysable, sinon le premier mot du code (hors commentaires et `(`)."""
    word = re.match(r"[\s(]*(\w*)", _NOT_CODE.sub(" ", sql))[1].lower()  # type: ignore[index]
    return unsupported_kind(sql) or {"with": "select", "": "vide"}.get(word, word)


def preflight(ops: list[tuple], columns: dict) -> str:
    """Les trois faits que le corpus donne sans analyse : forme de la cible declaree, type
    d'instruction, formes non reconnues. Imprime avant l'analyse, donc disponible meme si
    elle echoue ensuite."""
    owners = owners_index(columns)
    kinds: Counter = Counter()
    cibles: Counter = Counter()
    formes: Counter = Counter()
    ambigues = []
    for op in ops:
        cible, sql = (op[4] or "").strip().upper(), op[5] or ""
        kinds[statement_kind(sql)] += 1
        formes.update(odd_templates(sql))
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
    out = {"op": op_id(op), "cible": cible, "lignes": sql.count("\n") + 1, "aretes": []}
    if kind := unsupported_kind(sql):
        return out | {"statut": f"non_analysable:{kind}"}
    out["templates"] = odd_templates(sql)
    target = target_of(cible) or None  # sans cible : seuls les INSERT/MERGE nomment leur table
    start = time.perf_counter()
    try:
        with time_limit(TIMEOUT):
            edges = lineage(sql, columns=True, schema=_state["schema"], target=target)
    except Timeout:
        return out | {"statut": "timeout", "secondes": TIMEOUT}
    except Exception as err:
        return out | {
            "statut": "erreur",
            "message": short_error(err),
            "contexte": error_context(err),
            "secondes": _since(start),
        }

    # Par nom de colonne : l'INSERT peut nommer sa table sans schema alors que la cible est
    # resolue avec (INSERT INTO T vs SDETRG.T), les noms de table ne se comparent donc pas.
    # Seuls les liens de valeur donnent une source a une colonne ; un lien `table` (un `*` sur
    # une table hors dictionnaire) couvre des colonnes inconnues de la cible.
    sources: dict[str, set[str]] = {}
    for e in edges:
        if e["kind"] == VALUE:
            sources.setdefault(e["target"].rsplit(".", 1)[-1], set()).add(e["source"])
    behind_star = any(e["kind"] == TABLE for e in edges)
    names = []
    if target:
        names = _state["schema"].column_names(
            exp.to_table(prepare(target, _state["schema"]), dialect="oracle")
        )
    wanted = names or list(sources)
    missing = [c for c in wanted if c not in sources]
    star = [c for c in wanted if any(s.endswith(".*") for s in sources.get(c, ()))]
    star += missing if behind_star else []  # peut-etre derriere le `*` : pas une absence
    none = [] if behind_star else missing
    dl = [c for c in wanted if c.startswith("DL_")]
    tables = {e["source"].rsplit(".", 1)[0] for e in edges}  # filtres compris
    unknown = sorted(
        t for t in tables if t.rsplit(".", 1)[-1] not in _state["owners"] and t.upper() not in NOISE
    )
    declared = _state["trac"].get(trac_name(cible), set()) if cible else set()
    used = {trac_name(t) for t in tables if not t.split(".")[0].endswith("STG")}
    aretes = {
        (qualify_node(e["source"]), qualify_node(e["target"]), e["kind"]): None for e in edges
    }
    return out | {
        "aretes": [list(a) for a in aretes],
        "statut": "ok" if edges else ("vide" if target else "sans_cible"),
        "secondes": _since(start),
        "colonnes": len(wanted),
        "exactes": len(wanted) - len(star) - len(none),
        "etoile": len(star),
        "sans_source": len(none),
        "colonnes_sans_source": none,
        "dl": len(dl),  # colonnes techniques de chargement (DL_), souvent des constantes
        "dl_avec_source": len([c for c in dl if c not in none and c not in star]),
        "inconnues": unknown,
        "hors_trac": sorted(used - declared - NOISE) if declared else None,
    }


def _since(start: float) -> float:
    return round(time.perf_counter() - start, 2)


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

    times = sorted(r["secondes"] for r in rows if "secondes" in r)
    if times:
        p95 = times[int(len(times) * 0.95) - 1]
        lines += ["", f"Temps par operation : mediane {statistics.median(times)} s, "
                  f"p95 {p95} s, max {times[-1]} s"]  # fmt: skip
    slow = sorted((r for r in rows if "secondes" in r), key=lambda r: -r["secondes"])[:5]
    lines += [f"  {r['secondes']:>7} s  {r['lignes']:>5} lignes  {r['op']}" for r in slow]

    # Le graphe se raccorde-t-il ? Une table lue que rien n'ecrit est une source primaire (STG
    # chargee de l'exterieur) ou une chaine coupee (PL/SQL, echec, hors perimetre).
    links = [a for r in rows for a in r.get("aretes", ())]
    written = {t.rsplit(".", 1)[0] for _, t, *_ in links}
    read = Counter(s.rsplit(".", 1)[0] for s, *_ in links)
    kinds = Counter(a[2] if len(a) > 2 else VALUE for a in links)
    lines += ["", f"Graphe : {len(links)} liens colonne ; tables lues alimentees par une "
              f"operation ou une vue : {len(read.keys() & written)}/{len(read)}",
              f"  dont filtres (WHERE, ON, GROUP BY...) : {kinds[FILTER]} ; "
              f"niveau table (* non developpe) : {kinds[TABLE]}"]  # fmt: skip
    # ALL_DEPENDENCIES ne connait que les objets compiles : les vues, pas les operations.
    views = sum(len(r.get("aretes", ())) for r in rows if r["op"].startswith(f"{VIEW}."))
    lines.append(f"  issus des vues, seuls visibles par ALL_DEPENDENCIES (niveau table) : "
                 f"{views}/{len(links)} ({views / max(len(links), 1):.0%})")  # fmt: skip
    cut = [(t, n) for t, n in read.most_common() if t not in written and "STG." not in t + "."]
    lines.append("  tables hors STG lues mais jamais ecrites (sources ou chaines coupees) :")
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

    checked = [r for r in ok if r["hors_trac"] is not None]
    clean = sum(1 for r in checked if not r["hors_trac"])
    lines += ["", f"Sources lues absentes de V_M_TRAC_DATA : {len(checked) - clean} operations "
              f"sur {len(checked)} verifiees"]  # fmt: skip
    lines += [f"  {r['op']} : {', '.join(r['hors_trac'][:6])}" for r in checked if r["hors_trac"]][
        :10
    ]
    return "\n".join(lines)


def column_states(rows: list[dict], columns: dict) -> dict[str, dict[str, str]]:
    """{SCHEMA.TABLE: {colonne: etat}} des tables ecrites par une operation ou une vue, sur tout
    le graphe : chaque colonne comptee une fois, quel que soit le nombre d'operations qui ecrivent
    sa table. Etat : `source` (un lien de valeur), `etoile` (peut-etre derriere un `*` non
    developpe) ou `sans_source`."""
    fed: dict[str, set[str]] = {}  # table ecrite -> colonnes qui ont une source
    star: set[str] = set()  # noeuds derriere un `*` : `T.COL`, ou `T.*` pour toute la table
    for source, target, kind in (a for r in rows for a in r.get("aretes", ())):
        table, column = target.rsplit(".", 1)
        known = fed.setdefault(table, set())
        if kind == TABLE or source.endswith(".*"):
            star.add(target)
        elif kind == VALUE:
            known.add(column)
    states: dict[str, dict[str, str]] = {}
    for table, known in fed.items():
        owner, _, name = table.partition(".")
        for column in columns.get(owner, {}).get(name, ()):
            behind = {f"{table}.{column}", f"{table}.*"} & star
            state = "source" if column in known else "etoile" if behind else "sans_source"
            states.setdefault(table, {})[column] = state
    return states


def table_summary(states: dict[str, dict[str, str]]) -> str:
    count = Counter(s for cols in states.values() for s in cols.values())
    total = sum(count.values())
    lines = [f"Colonnes des tables ecrites, chacune comptee une fois : {total} "
             f"({len(states)} tables)"]  # fmt: skip
    for key, label in (("source", "avec source"), ("etoile", "derriere un * non developpe"),
                       ("sans_source", "sans source (constante, DEFAULT, echec)")):  # fmt: skip
        lines.append(f"  {label:39} {count[key]:7}  {count[key] / max(total, 1):4.0%}")
    missing = {t: [c for c, s in cols.items() if s == "sans_source"] for t, cols in states.items()}
    dl = sum(c.startswith("DL_") for cols in missing.values() for c in cols)
    lines.append(f"  dont colonnes DL_ (chargement) : {dl}")
    lines.append("  tables avec le plus de colonnes sans source (toutes : sans_source.csv) :")
    worst = sorted(((len(c), t, c) for t, c in missing.items() if c), reverse=True)[:10]
    lines += [
        f"  {n:6} x {t} : {', '.join(c[:6])}{' ...' if n > 6 else ''}" for n, t, c in worst
    ] or ["  aucune"]
    return "\n".join(lines)


def write_unfed(states: dict[str, dict[str, str]]) -> None:
    """sans_source.csv : une ligne par colonne qu'aucune operation ni vue n'alimente."""
    with (OUT / "sans_source.csv").open("w", newline="") as f:
        out = csv.writer(f)
        out.writerow(("table", "colonne"))
        for table, cols in sorted(states.items()):
            out.writerows((table, c) for c, s in cols.items() if s == "sans_source")


def compare_dependencies(rows: list[dict], dependencies: set[tuple[str, str]]) -> str:
    """Tables lues par chaque vue analysee, selon le lignage et selon ALL_DEPENDENCIES : ce que
    le dictionnaire voit et que le parseur rate, et l'inverse."""
    ours = {
        r["cible"]: {s.rsplit(".", 1)[0] for s, *_ in r["aretes"]}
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
        slug = re.sub(r"\W+", "_", mode.lower())[:60].strip("_")
        header = (
            f"-- {count} operation(s) : {mode}\n-- premiere : {row['op']}"
            f" (cible {row.get('cible')}, {row.get('lignes')} lignes)\n"
            f"-- formes non reconnues : {row.get('templates') or 'aucune'}\n"
            f"-- contexte : {row.get('contexte') or '-'}\n\n"
        )
        (out / f"{rank:02d}_{count:04d}_{slug}.sql").write_text(header + sql_of.get(row["op"], ""))
    return len(modes)


def write_graph(rows: list[dict], ops: list[tuple]) -> int:
    """Ecrit le graphe colonne de toutes les operations (fichier remplace d'un coup : le MCP
    peut le lire pendant l'ecriture)."""
    by_id = {op_id(op): op for op in ops}
    tmp = GRAPH.with_suffix(".tmp")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with tmp.open("w", newline="") as f:
        out = csv.writer(f)
        out.writerow(Edge._fields)
        for row in rows:
            if op := by_id.get(row["op"]):
                out.writerows([*a[:2], op[0], op[1], op[2], *a[2:]] for a in row.get("aretes", ()))
                count += len(row.get("aretes", ()))
    tmp.replace(GRAPH)
    return count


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
        edges = lineage(sql, columns=True, schema=_state["schema"], target=target)
        declared = sorted(trac.get(trac_name(cible or ""), ()))
        aretes = sorted(edges, key=lambda e: e["target"])
        lines = [
            f"# {row['op']} -> {target}",
            "",
            f"Sources declarees (V_M_TRAC_DATA) : {', '.join(declared) or 'aucune'}",
            f"Couverture : {row['exactes']}/{row['colonnes']} colonnes avec source",
            "",
            "## Aretes colonne calculees",
            *(f"- `{e['source']}` -> `{e['target']}`" for e in aretes),
            "",
            "## SQL",
            "```sql",
            sql.strip(),
            "```",
        ]
        (out / f"{row['op']}.md").write_text("\n".join(lines))
    return len(good)


def load(cibles: list[str], limit: int | None) -> tuple[list[tuple], dict, dict]:
    """Operations, dictionnaire et TRAC_DATA, lus en base."""
    params = {f"cible_{i}": c.strip().upper() for i, c in enumerate(cibles)}
    where = f"target_table IN ({', '.join(':' + n for n in params)})" if cibles else "1 = 1"
    sql = OPERATIONS.format(source=framework.operations(), where=where)
    _, ops = client.fetch(sql, params, max_rows=limit or ALL, max_seconds=LOAD_SECONDS)
    columns: dict = {}
    _, rows = client.fetch(DICTIONARY_COLUMNS, max_rows=ALL, max_seconds=LOAD_SECONDS)
    for owner, table, column, data_type in rows:
        columns.setdefault(owner, {}).setdefault(table, {})[column] = data_type
    names = ", ".join(":" + n for n in params)
    where = f"view_name IN ({names})" if cibles else "1 = 1"
    _, views = client.fetch(
        VIEWS.format(where=where), params, max_rows=limit or ALL, max_seconds=LOAD_SECONDS
    )
    ops += [(VIEW, f"{o}.{v}", 0, None, f"{o}.{v}", text) for o, v, text in views]
    sql = TRAC_DATA_ALL.format(
        source=framework.union(framework.TRAC_DATA, "source_name, target_name, validity_end_date")
    )
    trac: dict[str, set[str]] = {}
    for target, source in client.fetch(sql, max_rows=ALL, max_seconds=LOAD_SECONDS)[1]:
        trac.setdefault(target.upper(), set()).add(source.upper())
    return ops, columns, trac


def main() -> None:
    parser = argparse.ArgumentParser(prog="vivia-lineage-coverage", description=__doc__)
    parser.add_argument(
        "cibles", nargs="*", help="seulement les operations qui ecrivent ces tables"
    )
    parser.add_argument("-n", type=int, help="nombre maximal d'operations")
    parser.add_argument("-j", type=int, default=4, help="processus en parallele")
    parser.add_argument(
        "--resume", action="store_true", help="reprend report.jsonl : refait seulement les erreurs"
    )
    args = parser.parse_args()

    ops, columns, trac = load([c.upper() for c in args.cibles], args.n)
    print(f"{len(ops)} operations, {sum(map(len, columns.values()))} tables au dictionnaire")
    OUT.mkdir(parents=True, exist_ok=True)
    before = preflight(ops, columns)
    (OUT / "preflight.txt").write_text(before + "\n")
    print(before)
    report = OUT / "report.jsonl"
    kept = (
        [json.loads(x) for x in report.read_text().splitlines()]
        if args.resume and report.exists()
        else []
    )
    # Les erreurs sont refaites (le code change), et les lignes d'avant le graphe (sans `aretes`)
    # ou d'avant les filtres (aretes sans leur nature).
    rows = [
        r
        for r in kept
        if r["statut"] != "erreur" and "aretes" in r and all(len(a) == 3 for a in r["aretes"])
    ]
    done = {r["op"] for r in rows}
    jobs = [op for op in ops if op_id(op) not in done]
    print(f"{len(jobs)} a analyser, {len(done)} deja faites", file=sys.stderr)
    pool = ProcessPoolExecutor(args.j, initializer=init, initargs=(columns, trac))
    with report.open("w") as out, pool:
        for row in rows:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
        for i, row in enumerate(pool.map(analyze, jobs, chunksize=1), 1):
            rows.append(row)
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()  # rien n'est perdu si le script s'arrete : --resume reprend
            if i % 100 == 0:
                print(f"  {i}/{len(jobs)}", file=sys.stderr)
    states = column_states(rows, columns)
    write_unfed(states)
    summary = "\n\n".join(
        [summarize(rows), table_summary(states), compare_dependencies(rows, view_dependencies())]
    )
    modes = dump_failures(rows, ops)
    init(columns, trac)  # meme etat que les process, pour l'echantillon ci-dessous
    sampled = write_sample(ops, rows, trac)
    if not args.cibles and not args.n:  # un run partiel n'ecrase pas le graphe complet
        summary += f"\n\nGraphe : {write_graph(rows, ops)} liens dans {GRAPH}."
    summary += (
        f"\n\n{modes} mode(s) d'echec distinct(s) dans {OUT / 'failures'} (un .sql chacun)."
        f"\n{sampled} operation(s) a relire dans {OUT / 'sample'}."
    )
    (OUT / "summary.txt").write_text(summary + "\n")
    print(summary)


if __name__ == "__main__":
    main()
