from typing import Annotated

from pydantic import Field

from vivia.oracle import client
from vivia.oracle.format import markdown_table
from vivia.oracle.identifiers import ensure_identifier, resolve
from vivia.oracle.sql_guard import ensure_safe_fragment
from vivia.tools import tool

WHERE_REQUIRED_ABOVE = 1_000_000  # lignes au-dela desquelles un filtre est obligatoire

# --- queries ---

NUM_ROWS = "SELECT num_rows FROM all_tables WHERE owner = :o AND table_name = :t"
COUNTS = "SELECT COUNT(*), COUNT(DISTINCT {keys}) FROM {obj} {where}"
DUPLICATES = (
    "SELECT {keys}, COUNT(*) occurrences FROM {obj} {where} "
    "GROUP BY {keys} HAVING COUNT(*) > 1 FETCH FIRST 5 ROWS ONLY"
)

# --- format ---


def _report(keys: str, total: int, distinct: int, dups: tuple[list, list] | None) -> str:
    lines = [f"lignes : {total} — cles distinctes ({keys}) : {distinct}"]
    if dups:
        lines += ["", "### Exemples de doublons", markdown_table(*dups, limit=5)]
    return "\n".join(lines)


# --- tool ---


@tool
def check_grain(
    table: Annotated[
        str, Field(description="Table or view, 'SCHEMA.NAME' or bare name (e.g. 'D_TIERS').")
    ],
    key_columns: Annotated[
        list[str], Field(description="Columns of the candidate key (e.g. ['id_tiers']).")
    ],
    where: Annotated[
        str | None,
        Field(
            description="WHERE clause without the keyword, required on large tables "
            "(e.g. \"date_maj >= DATE '2026-01-01'\")."
        ),
    ] = None,
) -> str:
    """Count rows and distinct keys over `key_columns`, and show 5 duplicates if any.

    `where` is required above one million rows.

    Example: check_grain("DMDTRG.D_TIERS", ["id_tiers"])
    """
    obj = resolve(table)
    keys = ", ".join(ensure_identifier(c) for c in key_columns)
    if where:
        ensure_safe_fragment(where)
    size = client.fetch(NUM_ROWS, {"o": obj.schema, "t": obj.name})[1]
    num_rows = size[0][0] if size else None
    if num_rows and num_rows > WHERE_REQUIRED_ABOVE and not where:
        return f"Erreur : {obj} fait ~{num_rows:,} lignes, un filtre est obligatoire."
    clause = f"WHERE {where}" if where else ""
    total, distinct = client.fetch(COUNTS.format(keys=keys, obj=obj, where=clause))[1][0]
    dups = None
    if total != distinct:
        dups = client.fetch(DUPLICATES.format(keys=keys, obj=obj, where=clause))
    return _report(keys, total, distinct, dups)
