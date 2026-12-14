from typing import Annotated

import oracledb
from pydantic import Field

from vivia import documentation
from vivia.documentation import Operation, text
from vivia.oracle import client, framework
from vivia.oracle.format import markdown_table, oracle_error
from vivia.oracle.framework import base_name
from vivia.oracle.identifiers import ObjectName, resolve
from vivia.oracle.profile import MAX_ROWS, SENTINELS, profile_of_the_day
from vivia.tools import tool

# --- queries ---

COLUMNS = """
    SELECT c.column_name, c.data_type, c.nullable, m.comments
    FROM all_tab_columns c
    LEFT JOIN all_col_comments m
      ON m.owner = c.owner AND m.table_name = c.table_name AND m.column_name = c.column_name
    WHERE c.owner = :owner AND c.table_name = :name
    ORDER BY c.column_id
"""
PK = """
    SELECT acc.column_name
    FROM all_constraints ac JOIN all_cons_columns acc
      ON acc.owner = ac.owner AND acc.constraint_name = ac.constraint_name
    WHERE ac.owner = :owner AND ac.table_name = :name AND ac.constraint_type = 'P'
    ORDER BY acc.position
"""
UNIQUE_INDEXES = """
    SELECT ai.index_name, aic.column_name
    FROM all_indexes ai JOIN all_ind_columns aic
      ON aic.index_owner = ai.owner AND aic.index_name = ai.index_name
    WHERE ai.owner = :owner AND ai.table_name = :name AND ai.uniqueness = 'UNIQUE'
    ORDER BY ai.index_name, aic.column_position
"""
# Pas de ligne : table non partitionnee.
PARTITION_KIND = (
    "SELECT partitioning_type FROM all_part_tables WHERE owner = :owner AND table_name = :name"
)
# Operations en cours qui ecrivent la table, une ligne par flux : TARGET_TABLE porte son nom
# commun (`base_name`), TARGET_SCHEMA un schema de sa zone ou un gabarit (`#SCHEMA#`).
WRITERS = (
    "SELECT chain_name, flow_name, LISTAGG(operation_nr, ', ') WITHIN GROUP (ORDER BY "
    "operation_nr) FROM ({source}) WHERE validity_end_date > SYSDATE AND target_table = :base "
    "AND (target_schema LIKE :zone OR INSTR(target_schema, '#') > 0) "
    "GROUP BY chain_name, flow_name ORDER BY chain_name, flow_name"
)
WRITERS_LIMIT = 30  # flux

# --- format ---


def _n(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def _pct(share: float) -> str:
    return "<1 %" if 0 < share < 0.005 else f"{share:.0%}".replace("%", " %")


def _short(value: object) -> str:
    return str(value)[:10] if hasattr(value, "year") else str(value)[:24]


def volume_text(profile: dict) -> str:
    """Nombre total de lignes, puis ce sur quoi le profil est calcule."""
    total = _n(profile["total"])
    count = {"exact": total, "estime": f"~{total} (estimation)", "minimum": f"au moins {total}"}
    if profile["sampled"]:
        scope = f"un echantillon aleatoire de {_n(profile['rows'])} lignes"
    elif profile["rows"] >= MAX_ROWS:
        scope = f"les {_n(profile['rows'])} premieres lignes (non aleatoire)"
    else:
        scope = "toutes les lignes"
    return f"Lignes : {count[profile['total_kind']]}. Profil calcule sur {scope}."


def profile_text(s: dict, rows: int) -> str:
    """Une colonne profilee en une ligne : nulls, valeurs, bornes, signalements."""
    if s["non_null"] == 0:
        return "vide (100 % null)"
    parts = [f"{_pct(1 - s['non_null'] / rows)} null"]
    if s["distinct"] == 1 and s["non_null"] == rows:
        return f"constante : {_short(s['min'])}"
    if s["values"]:
        top = ", ".join(
            f"{_short(v)}{' (sentinelle)' if str(v).upper() in SENTINELS else ''} {_pct(n / rows)}"
            for v, n in s["values"]
        )
        parts.append(f"{s['distinct']} valeurs : {top}")
    else:
        unique = s["non_null"] == rows and s["distinct"] >= 0.99 * rows and rows >= 20
        parts.append("unique sur l'echantillon" if unique else f"~{s['distinct']} valeurs")
    if s["kind"] != "text":
        parts.append(f"min {_short(s['min'])}, max {_short(s['max'])}")
    if s["kind"] == "num" and s["x"]:
        parts.append(f"{_pct(s['x'] / rows)} negatifs")
    if s["kind"] == "date" and s["x"]:
        parts.append(f"{_pct(s['x'] / rows)} a {_short(s['max'])} (sentinelle)")
    if s["kind"] == "date" and s["y"]:
        parts.append(f"{_pct(s['y'] / rows)} <= 1900-01-01 (sentinelle)")
    return ", ".join(parts)


def _profil(column: str, profile: dict | None) -> tuple[str, ...]:
    """La cellule `profil` d'une colonne, ou rien quand aucun profil n'a ete calcule."""
    if not profile:
        return ()
    stats = profile["columns"].get(column)
    return (profile_text(stats, profile["rows"]) if stats else "",)


def _described(docs: list[Operation] | str) -> dict[str, str]:
    """La description de chaque colonne, celle de la premiere operation qui en donne une."""
    found: dict[str, str] = {}
    for op in docs if isinstance(docs, list) else []:
        columns = op.doc.get("columns_description")
        for column, value in columns.items() if isinstance(columns, dict) else []:
            if text(value).strip():
                found.setdefault(str(column).strip().upper(), text(value))
    return found


def columns_table(cols: list[tuple], profile: dict | None, described: dict[str, str]) -> str:
    """Une ligne par colonne ; les colonnes `documentation` et `profil` n'existent que si la
    documentation decrit des colonnes et si le profil a ete calcule."""
    head = ["colonne", "type", "null", "commentaire"]
    head += (["documentation"] if described else []) + (["profil"] if profile else [])
    rows = [
        (f"`{c}`", t, "oui" if n == "Y" else "non", m,
         *((described.get(c, ""),) if described else ()), *_profil(c, profile))
        for c, t, n, m in cols
    ]  # fmt: skip
    return markdown_table(head, rows, len(rows))


def _documentation(docs: list[Operation] | str) -> list[str]:
    """Ce que les operations documentees disent de la table : chaque description une fois,
    avec la premiere operation qui la donne, pour describe_operation."""
    if isinstance(docs, str):
        return ["", "### Documentation", docs]
    first: dict[str, Operation] = {}
    for op in docs:
        first.setdefault(text(op.doc.get("table_description")).strip(), op)
    first.pop("", None)
    if not first:
        return []
    return [
        "",
        "### Documentation (resume du SQL des operations, a verifier)",
        *(f"- {d} ({op.chain}.{op.flow} op {op.operation_nr})" for d, op in first.items()),
    ]


def _keys(pk: list[tuple], uniques: list[tuple]) -> list[str]:
    """Ce que le dictionnaire declare sur l'unicite, l'absence comprise : peu de tables de cet
    entrepot ont une cle primaire, et rien ne distinguerait « aucune » de « pas regarde »."""
    groups: dict[str, list[str]] = {}
    for index, column in uniques:
        groups.setdefault(index, []).append(column)
    # Sans l'index qui applique la cle primaire : il la repeterait, sous un nom genere
    # (`SYS_C0012345`) quand la contrainte est declaree sans nom.
    keys = [c for (c,) in pk]
    groups = {i: c for i, c in groups.items() if c != keys}
    lines = ["", "### Cles"]
    if keys:
        lines.append(f"Cle primaire : {', '.join(keys)}")
    lines += [f"Index unique `{i}` : {', '.join(c)}" for i, c in groups.items()]
    if not pk and not groups:
        lines.append("Aucune cle declaree : etablir le grain avec check_grain.")
    return lines


def _writers(rows: list[tuple] | str) -> list[str]:
    """Les operations qui ecrivent la table, ou pourquoi elles n'ont pas ete lues."""
    lines = ["", "### Alimentee par"]
    if isinstance(rows, str):
        return [*lines, rows]
    if not rows:
        return [*lines, "Aucune operation du framework n'ecrit cette table."]
    return [
        *lines,
        markdown_table(["chain", "flow", "operation_nr"], rows, WRITERS_LIMIT),
        "",
        "Avec les valeurs d'une ligne : describe_operation(flow, operation_nr, chain) dit ce "
        "qu'elle fait, get_operation(flow, operation_nr, chain) donne son SQL.",
    ]


def report(
    obj: ObjectName,
    cols: list[tuple],
    pk: list[tuple],
    uniques: list[tuple],
    partition_kind: str | None,
    profile: dict | str | None = None,
    writers: list[tuple] | str | None = None,
    docs: list[Operation] | str | None = None,
) -> str:
    """`profile` : le dict de `oracle.profile.profile`, ou un texte qui dit pourquoi il manque.
    `writers` : les lignes de `WRITERS`, ou un texte qui dit pourquoi elles manquent.
    `docs` : les operations documentees qui ecrivent la table, ou pourquoi elles manquent."""
    docs = docs or []
    lines = [f"## {obj}", *_documentation(docs), "", "### Colonnes"]
    if isinstance(profile, dict):
        lines.append(volume_text(profile))
    elif profile:
        lines.append(profile)
    stats = profile if isinstance(profile, dict) and profile["rows"] else None
    lines += ["", columns_table(cols, stats, _described(docs))]
    lines += _keys(pk, uniques)
    if partition_kind:
        lines += ["", "### Partitionnement", partition_kind]
    if writers is not None:
        lines += _writers(writers)
    return "\n".join(lines)


# --- tool ---


def _documented(writers: list[tuple], base: str) -> list[Operation] | str:
    """Les operations documentees qui ecrivent la table : sa cible dans la doc est sans schema,
    les flux lus dans Oracle (`writers`, filtres sur sa zone) levent l'ambiguite."""
    flows = {(chain, flow) for chain, flow, _ in writers}
    try:
        ops = documentation.operations()
    except ValueError as err:  # absente ou illisible : le message dit quoi faire
        return str(err)
    return [op for op in ops if (op.chain, op.flow) in flows and op.target.strip().upper() == base]


@tool
def describe_table(
    table: Annotated[
        str,
        Field(
            description="Table or view, 'SCHEMA.TABLE' or bare name, an error if ambiguous "
            "(e.g. 'DMDTRG.D_TIERS')."
        ),
    ],
) -> str:
    """Describe a table or view: documentation, row count, profiled columns, keys and writers.

    Each column is profiled on a sample, without Oracle statistics: nulls, distinct values,
    frequent codes, bounds and sentinel values (9999-12-31, -1...). The writers are the ETL
    operations loading the table (or the table behind a view), with their flow and chain; the
    documentation is what the documented ones say of the table and its columns.

    Example: describe_table("DMDTRG.D_TIERS")
    """
    obj = resolve(table)
    params = {"owner": obj.schema, "name": obj.name}
    cols = client.fetch(COLUMNS, params)[1]
    if not cols:
        raise LookupError(f"{obj} introuvable. Utiliser search_objects pour verifier le nom.")
    pk = client.fetch(PK, params)[1]
    uniques = client.fetch(UNIQUE_INDEXES, params)[1]
    part = client.fetch(PARTITION_KIND, params)[1]
    partition_kind = part[0][0] if part else None
    try:  # le profil enrichit la fiche : sa panne ne doit jamais la faire echouer
        profile = profile_of_the_day(obj.schema, obj.name, tuple((c, t) for c, t, _, _ in cols))
    except oracledb.DatabaseError as err:
        profile = f"Profil non calcule ({oracle_error(err)})."
    base = base_name(str(obj))
    params = {"base": base, "zone": f"{obj.schema[:3]}%"}
    try:  # comme le profil : les vues du framework enrichissent la fiche, sans la conditionner
        writers = client.fetch(WRITERS.format(source=framework.operations()), params)[1]
    except oracledb.DatabaseError as err:
        writers = f"Operations non lues ({oracle_error(err)})."
    except LookupError as err:
        writers = f"Operations non lues ({err})."
    docs = _documented(writers, base) if isinstance(writers, list) and writers else []
    return report(obj, cols, pk, uniques, partition_kind, profile, writers, docs)
