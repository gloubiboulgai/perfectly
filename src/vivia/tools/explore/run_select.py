from itertools import accumulate
from typing import Annotated

from pydantic import Field

from vivia.display import ROWS, Display, table
from vivia.oracle import client
from vivia.oracle.format import markdown_table
from vivia.oracle.sql_guard import ensure_single_select
from vivia.tools import tool

# --- queries ---

CAPPED = "SELECT * FROM (\n{sql}\n) FETCH FIRST {limit} ROWS ONLY"

# --- format ---

# Caracteres de cellules lus par le modele, en lignes entieres : un budget, pas un nombre de
# lignes, pour que moins de colonnes donne plus de lignes. Le tableau, lui, a toutes les lignes.
BUDGET = 32_000


def _cell(value: object) -> str | None:
    text = None if value is None else str(value)
    return text if text is None or len(text) <= 200 else text[:200] + "…"


def _report(columns: list[str], rows: list[tuple]) -> str:
    """Le compte, puis les premieres lignes qui tiennent dans `BUDGET` (une au moins) ; pour la
    suite, le modele rescope ou pagine en SQL : l'outil n'a pas d'option pour en recevoir plus."""
    count = f"{len(rows)} ligne(s)" + (
        f" (lecture coupee a {ROWS} : il peut y en avoir plus)" if len(rows) == ROWS else ""
    )
    cells = [tuple(_cell(v) for v in row) for row in rows]
    sizes = accumulate(sum(len(v or "") + 3 for v in row) for row in cells)
    read = max(1, sum(size <= BUDGET for size in sizes))
    if read >= len(rows):
        return f"{count} :\n\n{markdown_table(columns, cells, read)}"
    return (
        f"{count}, les {read} premiere(s) ({BUDGET} caracteres au plus) :\n\n"
        f"{markdown_table(columns, cells[:read], read)}\n\n"
        f"Pour lire la suite : moins de colonnes, un filtre, ou paginer avec ORDER BY puis "
        f"OFFSET {read} ROWS FETCH NEXT n ROWS ONLY."
    )


# --- tool ---


@tool
def run_select(
    sql: Annotated[
        str,
        Field(
            description="One read-only SELECT or WITH statement, no trailing semicolon "
            "(e.g. 'SELECT * FROM DMDTRG.D_TIERS')."
        ),
    ],
) -> Display:
    """Run one read-only SELECT or WITH statement: you get the row count and the first rows.

    One statement (checked by sqlglot). You read the rows that fit a character budget: select
    fewer columns, filter, or page with ORDER BY and OFFSET for more. Aggregate in SQL to count.

    Example: run_select("SELECT * FROM DMDTRG.D_TIERS")
    """
    ensure_single_select(sql)
    columns, rows = client.fetch(CAPPED.format(sql=sql, limit=ROWS), max_rows=ROWS)
    return table(_report(columns, rows), sql, columns, rows)
