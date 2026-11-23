from typing import Annotated

from pydantic import Field

from vivia.oracle import client
from vivia.oracle.format import markdown_table
from vivia.oracle.sql_guard import ensure_single_select
from vivia.tools import tool

# --- queries ---

CAPPED = "SELECT * FROM (\n{sql}\n) FETCH FIRST {max_rows} ROWS ONLY"

# --- format ---


def _cell(value: object) -> str | None:
    text = None if value is None else str(value)
    return text if text is None or len(text) <= 200 else text[:200] + "…"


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
    max_rows: Annotated[
        int, Field(description="Maximum number of rows returned (FETCH FIRST).", ge=1, le=500)
    ] = 50,
) -> str:
    """Run one read-only SELECT or WITH statement and return its rows.

    A single statement is accepted (checked by sqlglot); FETCH FIRST is added automatically.

    Example: run_select("SELECT * FROM DMDTRG.D_TIERS", max_rows=10)
    """
    ensure_single_select(sql)
    columns, rows = client.fetch(CAPPED.format(sql=sql, max_rows=max_rows), max_rows=max_rows)
    return markdown_table(columns, [tuple(_cell(v) for v in row) for row in rows], max_rows)
