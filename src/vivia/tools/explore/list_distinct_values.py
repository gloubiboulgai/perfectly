from typing import Annotated

from pydantic import Field

from vivia.oracle import client
from vivia.oracle.identifiers import ensure_identifier, resolve
from vivia.tools import tool

LIMIT = 25

# --- queries ---

DISTINCT_VALUES = "SELECT DISTINCT {col} FROM {obj} ORDER BY {col} FETCH FIRST {limit} ROWS ONLY"

# --- format ---


def _report(col: str, rows: list[tuple]) -> str:
    values = ", ".join("NULL" if v is None else str(v) for (v,) in rows)
    text = f"`{col}` : {values}" if rows else f"`{col}` : aucune valeur."
    return text + (f" … (limite a {LIMIT})" if len(rows) >= LIMIT else "")


# --- tool ---


@tool
def list_distinct_values(
    table: Annotated[
        str, Field(description="Table or view, 'SCHEMA.NAME' or bare name (e.g. 'D_TIERS').")
    ],
    column: Annotated[
        str, Field(description="Column whose distinct values are listed (e.g. 'type_mouvement').")
    ],
) -> str:
    """List the sorted distinct values of a column (25 at most).

    Use it before filtering on a code or a label, instead of guessing its spelling or case.

    Example: list_distinct_values("SDATRG.MOUVEMENT", "type_mouvement")
    """
    obj, col = resolve(table), ensure_identifier(column)
    _, rows = client.fetch(DISTINCT_VALUES.format(col=col, obj=obj, limit=LIMIT), max_rows=LIMIT)
    return _report(col, rows)
