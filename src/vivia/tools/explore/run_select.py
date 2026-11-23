"""Execute un SELECT libre en lecture seule, borne en lignes et en temps."""

from typing import Annotated

from pydantic import Field

from vivia.oracle import client
from vivia.oracle import format as fmt
from vivia.oracle.sql_guard import ensure_single_select
from vivia.tools import tool
from vivia.tools.explore import queries

_DEFAULT_MAX_ROWS = 50


@tool
def run_select(
    sql: Annotated[
        str,
        Field(
            description="Une seule instruction SELECT ou WITH, lecture seule (verifiee par "
            "sqlglot). Pas de point-virgule final ni de second statement."
        ),
    ],
    max_rows: Annotated[
        int,
        Field(
            description="Nombre maximal de lignes renvoyees ; ajoute automatiquement en "
            "FETCH FIRST.",
            ge=1,
            le=500,
        ),
    ] = _DEFAULT_MAX_ROWS,
) -> str:
    """Execute un SELECT ou WITH deja ecrit, lecture seule. Une seule instruction (verifiee par
    sqlglot), `FETCH FIRST` ajoute automatiquement, delai maximal du compte applique.

    Exemple : run_select("SELECT * FROM DMDTRG.D_TIERS", max_rows=10)
    """
    ensure_single_select(sql)
    capped = queries.RUN_SELECT_CAPPED.format(sql=sql, max_rows=int(max_rows))
    columns, rows = client.fetch(capped, max_rows=max_rows)
    return fmt.run_select_table(columns, rows, max_rows)
