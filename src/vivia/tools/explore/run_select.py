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

SAMPLE = 20  # lignes montrees au modele ; l'utilisateur les voit toutes dans le tableau


def _cell(value: object) -> str | None:
    text = None if value is None else str(value)
    return text if text is None or len(text) <= 200 else text[:200] + "…"


def _report(columns: list[str], rows: list[tuple]) -> str:
    """Le compte, puis un echantillon aux cellules coupees : le modele agrege en SQL plutot que
    de lire des lignes."""
    count = f"{len(rows)} ligne(s)" + (
        f" (lecture coupee a {ROWS} : il peut y en avoir plus)" if len(rows) == ROWS else ""
    )
    sample = [tuple(_cell(v) for v in row) for row in rows[:SAMPLE]]
    head = f"{count}, les {SAMPLE} premieres :" if len(rows) > SAMPLE else f"{count} :"
    return f"{head}\n\n{markdown_table(columns, sample, SAMPLE)}"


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
    """Run one read-only SELECT or WITH statement: you get the row count and a sample.

    A single statement is accepted (checked by sqlglot); FETCH FIRST is added automatically.
    The user sees every row in a table: comment it, never copy it. Aggregate in SQL to count.

    Example: run_select("SELECT * FROM DMDTRG.D_TIERS")
    """
    ensure_single_select(sql)
    columns, rows = client.fetch(CAPPED.format(sql=sql, limit=ROWS), max_rows=ROWS)
    return table(_report(columns, rows), columns, rows)
